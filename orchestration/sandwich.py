"""4-step 'dbt Sandwich' pipeline runner for Kost Compass.

Execution order:
1. ``ingest_and_unpack``: Acquire raw listings and unpack into ``raw.<source>_captures``.
2. ``dbt_staging``: ``dbt run --select staging`` (Pass 1: uniform room contract + enrichment queue).
3. ``evidence_router_drain``: Run ``EvidenceRouter.drain()`` on uncached texts into ``raw.evidence_*``.
4. ``dbt_build_core_and_marts``: ``dbt build --select snapshots intermediate marts`` (Pass 2 + WAP gates).
"""

from __future__ import annotations

import subprocess
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import Any

from kost_compass.contracts import RedactedText
from kost_compass.evidence.router import EvidenceRouter, RouterBatchResult, TaskRouteConfig

DBT_STAGING_ARGS: tuple[str, ...] = ('run', '--select', 'staging')
DBT_CORE_AND_MARTS_ARGS: tuple[str, ...] = ('build', '--select', 'snapshots', 'intermediate', 'marts')


class StepName(StrEnum):
    INGEST_UNPACK = 'ingest_and_unpack'
    DBT_STAGING = 'dbt_staging'
    EVIDENCE_DRAIN = 'evidence_router_drain'
    DBT_BUILD = 'dbt_build_core_and_marts'


@dataclass(frozen=True, slots=True)
class StepOutcome:
    step: StepName
    status: str  # 'succeeded' | 'failed' | 'skipped'
    elapsed_ms: int
    details: dict[str, Any] = field(default_factory=dict)
    error: str | None = None


@dataclass(frozen=True, slots=True)
class SandwichRunResult:
    run_id: str
    started_at: datetime
    finished_at: datetime
    status: str  # 'succeeded' | 'failed'
    steps: tuple[StepOutcome, ...]

    @property
    def execution_order(self) -> tuple[str, ...]:
        return tuple(s.step.value for s in self.steps if s.status != 'skipped')


def subprocess_dbt_runner(
    args: Sequence[str],
    *,
    project_dir: Path | None = None,
    profiles_dir: Path | None = None,
) -> dict[str, Any]:
    """Execute ``dbt`` via subprocess and raise ``RuntimeError`` on non-zero exit."""
    cmd = ['dbt', *args]
    if project_dir is not None:
        cmd.extend(['--project-dir', str(project_dir)])
    if profiles_dir is not None:
        cmd.extend(['--profiles-dir', str(profiles_dir)])
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(
            f'dbt command failed (exit {proc.returncode}): {proc.stderr.strip() or proc.stdout.strip()}'
        )
    return {'command': cmd, 'returncode': proc.returncode, 'stdout': proc.stdout}


class SandwichOrchestrator:
    """Executes the 4-step dbt Sandwich pipeline in strict sequence."""

    def __init__(
        self,
        *,
        ingest_fn: Callable[[], dict[str, Any]] | None = None,
        dbt_runner: Callable[[Sequence[str]], dict[str, Any]] | None = None,
        enrichment_loader: Callable[[], Sequence[RedactedText]] | None = None,
        evidence_router: EvidenceRouter | None = None,
        evidence_sink: Callable[[RouterBatchResult], dict[str, Any]] | None = None,
        dbt_project_dir: Path | None = None,
        dbt_profiles_dir: Path | None = None,
    ):
        self._ingest_fn = ingest_fn or (lambda: {'captured_rows': 0})
        self._dbt_runner = dbt_runner or (
            lambda args: subprocess_dbt_runner(
                args, project_dir=dbt_project_dir, profiles_dir=dbt_profiles_dir,
            )
        )
        self._enrichment_loader = enrichment_loader or (lambda: ())
        self._evidence_router = evidence_router or EvidenceRouter(TaskRouteConfig.default())
        self._evidence_sink = evidence_sink

    def step_ingest_and_unpack(self) -> dict[str, Any]:
        return dict(self._ingest_fn() or {})

    def step_dbt_staging(self) -> dict[str, Any]:
        return dict(self._dbt_runner(list(DBT_STAGING_ARGS)) or {})

    def step_evidence_drain(self) -> dict[str, Any]:
        texts = tuple(self._enrichment_loader())
        batch = self._evidence_router.drain(texts)
        sink_details = dict(self._evidence_sink(batch) or {}) if self._evidence_sink else {}
        return {
            'inputs_processed': len(batch.items),
            'evidence_runs': len(batch.evidence_runs),
            'extracted_claims': len(batch.extracted_claims),
            'extracted_summaries': len(batch.extracted_summaries),
            'budget_exhausted_providers': sorted(batch.budget_exhausted_providers),
            'batch': batch,
            **sink_details,
        }

    def step_dbt_build(self) -> dict[str, Any]:
        return dict(self._dbt_runner(list(DBT_CORE_AND_MARTS_ARGS)) or {})

    def run(
        self,
        run_id: str | None = None,
        *,
        stop_on_failure: bool = True,
    ) -> SandwichRunResult:
        started_at = datetime.now(timezone.utc)
        effective_run_id = run_id or f'sandwich-{started_at.strftime("%Y%m%dT%H%M%SZ")}'
        pipeline: tuple[tuple[StepName, Callable[[], dict[str, Any]]], ...] = (
            (StepName.INGEST_UNPACK, self.step_ingest_and_unpack),
            (StepName.DBT_STAGING, self.step_dbt_staging),
            (StepName.EVIDENCE_DRAIN, self.step_evidence_drain),
            (StepName.DBT_BUILD, self.step_dbt_build),
        )
        outcomes: list[StepOutcome] = []
        failed = False
        for step_name, fn in pipeline:
            if failed and stop_on_failure:
                outcomes.append(StepOutcome(step=step_name, status='skipped', elapsed_ms=0))
                continue
            t0 = time.monotonic()
            try:
                details = fn()
            except Exception as exc:
                elapsed_ms = round((time.monotonic() - t0) * 1000)
                outcomes.append(StepOutcome(
                    step=step_name,
                    status='failed',
                    elapsed_ms=elapsed_ms,
                    error=str(exc),
                ))
                failed = True
            else:
                elapsed_ms = round((time.monotonic() - t0) * 1000)
                outcomes.append(StepOutcome(
                    step=step_name,
                    status='succeeded',
                    elapsed_ms=elapsed_ms,
                    details=details,
                ))
        finished_at = datetime.now(timezone.utc)
        return SandwichRunResult(
            run_id=effective_run_id,
            started_at=started_at,
            finished_at=finished_at,
            status='failed' if failed else 'succeeded',
            steps=tuple(outcomes),
        )


__all__ = [
    'DBT_CORE_AND_MARTS_ARGS',
    'DBT_STAGING_ARGS',
    'SandwichOrchestrator',
    'SandwichRunResult',
    'StepName',
    'StepOutcome',
    'subprocess_dbt_runner',
]
