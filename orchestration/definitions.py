"""Dagster asset & schedule definitions for the Kost Compass 4-step dbt Sandwich.

Imports cleanly even when ``dagster`` / ``dagster_dbt`` are not installed in a
minimal virtual environment, exposing an equivalent offline asset graph so
orchestration topology and execution can be verified in unit tests.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from .sandwich import SandwichOrchestrator

try:
    import dagster as _dg
    DAGSTER_AVAILABLE = True
except ImportError:  # pragma: no cover - exercised in minimal .venv
    _dg = None
    DAGSTER_AVAILABLE = False


@dataclass(frozen=True, slots=True)
class OfflineAssetSpec:
    name: str
    fn: Callable[..., Any]
    deps: tuple[str, ...] = ()
    group_name: str = 'default'
    description: str = ''

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        return self.fn(*args, **kwargs)


@dataclass(frozen=True, slots=True)
class OfflineJobSpec:
    name: str
    selection: tuple[str, ...]
    description: str = ''


@dataclass(frozen=True, slots=True)
class OfflineScheduleSpec:
    name: str
    job_name: str
    cron_schedule: str
    execution_timezone: str = 'UTC'
    description: str = ''


@dataclass(frozen=True, slots=True)
class OfflineDefinitions:
    assets: tuple[OfflineAssetSpec, ...] = ()
    jobs: tuple[OfflineJobSpec, ...] = ()
    schedules: tuple[OfflineScheduleSpec, ...] = ()

    def dependency_graph(self) -> dict[str, tuple[str, ...]]:
        return {asset.name: asset.deps for asset in self.assets}


def _asset(
    *,
    name: str,
    deps: Sequence[Any] = (),
    group_name: str = 'default',
    description: str = '',
):
    if DAGSTER_AVAILABLE:
        return _dg.asset(name=name, deps=list(deps), group_name=group_name, description=description)

    dep_names = tuple(d.name if isinstance(d, OfflineAssetSpec) else str(d) for d in deps)

    def decorator(fn: Callable[..., Any]) -> OfflineAssetSpec:
        return OfflineAssetSpec(
            name=name,
            fn=fn,
            deps=dep_names,
            group_name=group_name,
            description=description,
        )

    return decorator


def build_definitions(orchestrator: SandwichOrchestrator | None = None):
    """Build Dagster (or offline fallback) definitions for the 4-step dbt Sandwich."""
    runner = orchestrator or SandwichOrchestrator()

    @_asset(
        name='raw_source_captures',
        group_name='ingestion',
        description='Step 1: Acquire and unpack source listings into raw.<source>_captures.',
    )
    def raw_source_captures() -> dict[str, Any]:
        return runner.step_ingest_and_unpack()

    @_asset(
        name='dbt_staging_models',
        deps=[raw_source_captures],
        group_name='dbt_pass_1',
        description='Step 2: dbt run --select staging (uniform room contract & enrichment queue).',
    )
    def dbt_staging_models() -> dict[str, Any]:
        return runner.step_dbt_staging()

    @_asset(
        name='raw_evidence_enrichment',
        deps=[dbt_staging_models],
        group_name='evidence_router',
        description='Step 3: Two-tier EvidenceRouter drain into raw.evidence_runs & raw.extracted_*.',
    )
    def raw_evidence_enrichment() -> dict[str, Any]:
        return runner.step_evidence_drain()

    @_asset(
        name='dbt_core_and_marts',
        deps=[raw_evidence_enrichment],
        group_name='dbt_pass_2',
        description='Step 4: dbt build --select snapshots intermediate marts (with WAP circuit breakers).',
    )
    def dbt_core_and_marts() -> dict[str, Any]:
        return runner.step_dbt_build()

    assets = (
        raw_source_captures,
        dbt_staging_models,
        raw_evidence_enrichment,
        dbt_core_and_marts,
    )

    if DAGSTER_AVAILABLE:
        sandwich_job = _dg.define_asset_job(
            name='kost_compass_sandwich_job',
            selection=_dg.AssetSelection.all(),
            description='Full 4-step dbt Sandwich refresh.',
        )
        daily_schedule = _dg.ScheduleDefinition(
            name='daily_kost_compass_sandwich_schedule',
            job=sandwich_job,
            cron_schedule='0 19 * * *',
            execution_timezone='UTC',
            description='Daily 02:00 WIB (19:00 UTC) Kost Compass warehouse refresh.',
        )
        return _dg.Definitions(
            assets=list(assets),
            jobs=[sandwich_job],
            schedules=[daily_schedule],
        )

    sandwich_job = OfflineJobSpec(
        name='kost_compass_sandwich_job',
        selection=tuple(a.name for a in assets),
        description='Full 4-step dbt Sandwich refresh.',
    )
    daily_schedule = OfflineScheduleSpec(
        name='daily_kost_compass_sandwich_schedule',
        job_name=sandwich_job.name,
        cron_schedule='0 19 * * *',
        execution_timezone='UTC',
        description='Daily 02:00 WIB (19:00 UTC) Kost Compass warehouse refresh.',
    )
    return OfflineDefinitions(
        assets=assets,
        jobs=(sandwich_job,),
        schedules=(daily_schedule,),
    )


defs = build_definitions()

__all__ = [
    'DAGSTER_AVAILABLE',
    'OfflineAssetSpec',
    'OfflineDefinitions',
    'OfflineJobSpec',
    'OfflineScheduleSpec',
    'build_definitions',
    'defs',
]
