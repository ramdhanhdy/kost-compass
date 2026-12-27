"""Evidence task contracts returned by model and rule providers."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Protocol

from .base import (
    CONTRACT_VERSION, Count, Cost, Digest, FieldError, Probability, Record, Scalar, _NonEmpty,
    _Pattern, _Range, canonical_json, text_digest,
)
from .enums import (
    CLASSIFICATION_LABELS, ClaimField, ClassificationField, Delivery, ErrorCategory, Task, WorkState,
)
from .offers import Claim, EvidenceRef, RedactedText

__all__ = [
    'Classification', 'EvidenceResult', 'Provider', 'ProviderError', 'ProviderInfo', 'Summary',
    'TaskRequest', 'Usage', 'replay_key',
]

# --- Evidence tasks -------------------------------------------------------

@dataclass(frozen=True, slots=True, kw_only=True)
class ProviderInfo(Record):
    provider: str
    model: str | None
    model_version: str | None
    endpoint: str | None
    prompt_version: str
    prompt_digest: Digest
    schema_digest: Digest
    settings: dict[str, Scalar]


@dataclass(frozen=True, slots=True, kw_only=True)
class TaskRequest(Record):
    """Input of one evidence task. Extract and classify read ``text``; summarize reads ``claims``."""

    task: Task
    input_id: str
    policy_scope: str
    text: RedactedText | None = None
    claims: tuple[Claim, ...] = ()
    fields: tuple[ClaimField, ...] = ()
    questions: tuple[ClassificationField, ...] = ()

    @property
    def input_digest(self) -> str:
        return text_digest(canonical_json({
            'text': self.text.sha256 if self.text else None,
            'claims': [c.to_dict() for c in self.claims],
            'fields': list(self.fields), 'questions': list(self.questions)}))

    def _check(self) -> Iterator[FieldError]:
        if self.task == Task.SUMMARIZE:
            needed, banned = ('claims',), ('text', 'fields', 'questions')
        elif self.task == Task.EXTRACT:
            needed, banned = ('text', 'fields'), ('claims', 'questions')
        else:
            needed, banned = ('text', 'questions'), ('claims', 'fields')
        for name in needed:
            if not getattr(self, name):
                yield FieldError(name, 'required', f'is required for {self.task}')
        for name in banned:
            if getattr(self, name):
                yield FieldError(name, 'invalid_value', f'is not used for {self.task}')


def replay_key(request: TaskRequest, provider: ProviderInfo) -> str:
    """Cache key: input, task, policy scope and the full provider configuration."""
    return text_digest(canonical_json({
        'task': request.task, 'input_digest': request.input_digest,
        'policy_scope': request.policy_scope, 'provider': provider.to_dict()}))


@dataclass(frozen=True, slots=True, kw_only=True)
class Classification(Record):
    field: ClassificationField
    label: str
    confidence: Probability | None
    probabilities: dict[str, Probability] | None
    review_required: bool
    evidence_ref: EvidenceRef | None = None

    def _check(self) -> Iterator[FieldError]:
        labels = CLASSIFICATION_LABELS[self.field]
        if self.label not in labels:
            yield FieldError('label', 'unknown_value', 'must be one of: ' + ', '.join(labels))
        if self.label in ('unknown', 'conflicting') and not self.review_required:
            yield FieldError('review_required', 'status_mismatch', f'must be true for {self.label}')
        if self.probabilities is not None:
            if not set(self.probabilities) <= set(labels) or self.label not in self.probabilities:
                yield FieldError('probabilities', 'unknown_value', 'keys must be labels and include the chosen one')
            elif abs(sum(self.probabilities.values()) - 1) > 0.03:
                yield FieldError('probabilities', 'invalid_distribution', 'must sum to one')


@dataclass(frozen=True, slots=True, kw_only=True)
class Summary(Record):
    text: str
    claim_ids: Annotated[tuple[str, ...], _NonEmpty()]
    from_template: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class Usage(Record):
    """Null is not reported. A local rule costs 0 with cost_basis "local"."""

    input_tokens: Count | None
    output_tokens: Count | None
    cost: Cost | None
    currency: Annotated[str, _Pattern(r'[A-Z]{3}', 'must be a three-letter currency code')] | None
    cost_basis: str | None
    billing_uncertain: bool = False

    def _check(self) -> Iterator[FieldError]:
        if self.cost is not None:
            for name in ('currency', 'cost_basis'):
                if getattr(self, name) is None:
                    yield FieldError(name, 'required', 'is required with a cost')


@dataclass(frozen=True, slots=True, kw_only=True)
class ProviderError(Record):
    category: ErrorCategory
    message: str
    http_status: Annotated[int, _Range(100, 599)] | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class EvidenceResult(Record):
    """Envelope returned by every provider, whether it succeeded or not."""

    contract_version: str
    task: Task
    input_id: str
    input_digest: Digest
    replay_key: Digest
    provider: ProviderInfo
    status: WorkState
    delivery: Delivery
    attempts: Count
    started_at: datetime
    elapsed_ms: Count
    usage: Usage
    claims: tuple[Claim, ...] = ()
    classifications: tuple[Classification, ...] = ()
    summary: Summary | None = None
    review_required: bool = False
    raw_artifact_ref: str | None = None
    error: ProviderError | None = None

    def _check(self) -> Iterator[FieldError]:
        if self.contract_version != CONTRACT_VERSION:
            yield FieldError('contract_version', 'unsupported_version', f'must be {CONTRACT_VERSION}')
        succeeded = self.status == WorkState.SUCCEEDED
        if self.status in (WorkState.QUEUED, WorkState.RUNNING):
            yield FieldError('status', 'invalid_value', 'a result must be finished')
        elif succeeded == (self.error is not None):
            yield FieldError('error', 'status_mismatch', 'is required unless the task succeeded')
        if self.status == WorkState.INVALID and not self.review_required:
            yield FieldError('review_required', 'status_mismatch', 'must be true for invalid output')
        own = {Task.EXTRACT: 'claims', Task.CLASSIFY: 'classifications', Task.SUMMARIZE: 'summary'}[self.task]
        for name in ('claims', 'classifications', 'summary'):
            if getattr(self, name) and (name != own or not succeeded):
                yield FieldError(name, 'invalid_value', 'only a successful result carries its own task output')
        # No claims is a valid answer; no labels or summary is not.
        if succeeded and self.task != Task.EXTRACT and not getattr(self, own):
            yield FieldError(own, 'required', f'is required for a successful {self.task}')


class Provider(Protocol):
    """One evidence provider. ``run`` returns failures in the envelope instead of raising."""

    def info(self, task: Task) -> ProviderInfo: ...

    def run(self, request: TaskRequest) -> EvidenceResult: ...
