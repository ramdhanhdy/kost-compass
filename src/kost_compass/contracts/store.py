"""Review, resolution, run and store contracts."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, Self

from .base import Count, Digest, FieldError, Positive, Probability, Record, Scalar
from .enums import DataKind, ErrorCategory, Relationship, ResolutionDecision, ReviewAction, SightingOutcome, WorkState
from .offers import EvidenceRef, OfferBundle, SourcePolicy
from .providers import EvidenceResult, ProviderInfo, Usage
from .scenarios import Assumption, Scenario

__all__ = [
    'ResolutionEdge', 'ReviewDecision', 'Run', 'Sighting', 'Store', 'WorkItem',
]

# --- Review, resolution and runs ------------------------------------------

@dataclass(frozen=True, slots=True, kw_only=True)
class ReviewDecision(Record):
    """Append-only. ``claim_version`` is the version the reviewer saw; the first is 1."""

    decision_id: str
    claim_id: str
    claim_version: Positive
    action: ReviewAction
    before_value: Scalar | None
    after_value: Scalar | None
    reason: str
    reviewer: str
    decided_at: datetime
    evidence_ref: EvidenceRef | None = None

    def _check(self) -> Iterator[FieldError]:
        if self.action == ReviewAction.CORRECT and self.after_value is None:
            yield FieldError('after_value', 'required', 'is required for a correction')
        if self.action != ReviewAction.CORRECT and self.after_value != self.before_value:
            yield FieldError('after_value', 'invalid_value', 'may differ from before_value only for a correction')


@dataclass(frozen=True, slots=True, kw_only=True)
class ResolutionEdge(Record):
    """One decision about two observations. A later edge supersedes, never overwrites."""

    edge_id: str
    left_observation_id: str
    right_observation_id: str
    features: dict[str, Scalar]
    score: Probability | None
    relationship: Relationship
    decision: ResolutionDecision
    rationale: str
    model_version: str
    decided_at: datetime
    reviewer: str | None = None
    supersedes: str | None = None

    def _check(self) -> Iterator[FieldError]:
        if self.left_observation_id >= self.right_observation_id:
            yield FieldError('right_observation_id', 'invalid_pair', 'must sort after left_observation_id')
        if self.decision == ResolutionDecision.MERGE and self.relationship in (
                Relationship.DISTINCT, Relationship.INSUFFICIENT_EVIDENCE):
            yield FieldError('decision', 'status_mismatch', f'cannot merge a pair marked {self.relationship}')


@dataclass(frozen=True, slots=True, kw_only=True)
class Run(Record):
    run_id: str
    code_sha: str
    input_manifest_digest: Digest
    data_kind: DataKind
    task: str
    provider: ProviderInfo | None
    started_at: datetime
    attempts: Count
    elapsed_ms: Count
    usage: Usage
    counts: dict[str, Count]
    output_refs: tuple[str, ...]
    status: WorkState
    error_category: ErrorCategory | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkItem(Record):
    run_id: str
    key: str
    state: WorkState
    attempts: Count
    lease_expires_at: datetime | None = None
    error_category: ErrorCategory | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class Sighting(Record):
    offer_id: str
    version: Positive
    outcome: SightingOutcome
    observation_added: bool


class Store(Protocol):
    """Local persistence. docs/CONTRACTS.md states the behavior of each method."""

    def __enter__(self) -> Self: ...
    def __exit__(self, *exc: object) -> None: ...
    def close(self) -> None: ...
    def schema_version(self) -> int: ...

    def put_policy(self, policy: SourcePolicy) -> None: ...
    def get_policy(self, source_id: str) -> SourcePolicy | None: ...

    def record_sighting(self, bundle: OfferBundle) -> Sighting: ...
    def get_offer(self, offer_id: str, version: int | None = None) -> OfferBundle | None: ...
    def list_offers(self, *, data_kind: DataKind | None = None) -> tuple[OfferBundle, ...]: ...
    def offer_history(self, offer_id: str) -> tuple[OfferBundle, ...]: ...
    def purge_observation(self, observation_id: str) -> dict[str, int]: ...

    def save_scenario(self, scenario: Scenario) -> None: ...
    def get_scenario(self, scenario_id: str, version: int | None = None) -> Scenario | None: ...
    def set_override(self, scenario_id: str, assumption: Assumption) -> None: ...
    def reset_override(self, scenario_id: str, assumption_id: str, *, at: datetime) -> bool: ...
    def list_overrides(self, scenario_id: str) -> tuple[Assumption, ...]: ...

    def claim_version(self, claim_id: str) -> int: ...
    def add_review(self, decision: ReviewDecision) -> int: ...
    def list_reviews(self, claim_id: str) -> tuple[ReviewDecision, ...]: ...

    def add_edge(self, edge: ResolutionEdge) -> None: ...
    def list_edges(self, *, include_superseded: bool = False) -> tuple[ResolutionEdge, ...]: ...

    def save_run(self, run: Run) -> None: ...
    def get_run(self, run_id: str) -> Run | None: ...
    def enqueue_work(self, run_id: str, keys: Sequence[str]) -> int: ...
    def claim_work(self, run_id: str, *, now: datetime, lease_seconds: int) -> WorkItem | None: ...
    def finish_work(self, run_id: str, key: str, state: WorkState,
                    error_category: ErrorCategory | None = None) -> None: ...
    def list_work(self, run_id: str) -> tuple[WorkItem, ...]: ...

    def put_replay(self, result: EvidenceResult) -> None: ...
    def get_replay(self, key: str) -> EvidenceResult: ...

