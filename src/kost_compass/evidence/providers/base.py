"""The result envelope every provider returns, built in one place."""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal

from kost_compass.contracts import (CONTRACT_VERSION, Classification, Claim, ClaimField,
                                    Delivery, ErrorCategory, EvidenceResult, ProviderError,
                                    ProviderInfo, Summary, Task, TaskRequest, Usage, WorkState,
                                    replay_key)

NOT_REPORTED = Usage(input_tokens=None, output_tokens=None, cost=None, currency=None, cost_basis=None)
LOCAL_USAGE = Usage(input_tokens=None, output_tokens=None, cost=Decimal(0), currency='USD',
                    cost_basis='local')

_STATES = {
    ErrorCategory.TIMEOUT: WorkState.RETRYABLE,
    ErrorCategory.RATE_LIMITED: WorkState.RETRYABLE,
    ErrorCategory.UNAVAILABLE: WorkState.RETRYABLE,
    ErrorCategory.UNAUTHORIZED: WorkState.DENIED,
    ErrorCategory.COST_LIMIT: WorkState.DENIED,
    ErrorCategory.POLICY_DENIED: WorkState.DENIED,
    ErrorCategory.MALFORMED_OUTPUT: WorkState.INVALID,
    ErrorCategory.INVALID_CONFIDENCE: WorkState.INVALID,
    ErrorCategory.UNKNOWN_LABEL: WorkState.INVALID,
    ErrorCategory.SPAN_MISMATCH: WorkState.INVALID,
    ErrorCategory.UNSUPPORTED_AMOUNT: WorkState.INVALID,
}


class Failure(Exception):
    """A provider failure. It becomes an envelope; it never leaves ``run``.

    ``message`` is shown to people, so it never carries keys, headers or bodies.
    """

    def __init__(self, category: ErrorCategory, message: str, *, state: WorkState | None = None,
                 http_status: int | None = None, retry_after: float | None = None,
                 usage: Usage | None = None, raw_artifact_ref: str | None = None):
        super().__init__(message)
        self.category = category
        self.message = message
        self.state = state or _STATES.get(category, WorkState.TERMINAL)
        self.http_status = http_status
        self.retry_after = retry_after
        self.usage = usage
        self.raw_artifact_ref = raw_artifact_ref


@dataclass(frozen=True, slots=True, kw_only=True)
class Answer:
    """What a successful attempt produced."""

    claims: tuple[Claim, ...] = ()
    classifications: tuple[Classification, ...] = ()
    summary: Summary | None = None
    usage: Usage = NOT_REPORTED
    raw_artifact_ref: str | None = None


def claim_id(observation_id: str, field: ClaimField, start: int, end: int) -> str:
    return f'clm-{observation_id}-{field}-{start}-{end}'


def envelope(request: TaskRequest, info: ProviderInfo, *, status: WorkState, delivery: Delivery,
             attempts: int, started_at: datetime, elapsed_ms: int, usage: Usage,
             **payload) -> EvidenceResult:
    return EvidenceResult(
        contract_version=CONTRACT_VERSION, task=request.task, input_id=request.input_id,
        input_digest=request.input_digest, replay_key=replay_key(request, info), provider=info,
        status=status, delivery=delivery, attempts=attempts, started_at=started_at,
        elapsed_ms=elapsed_ms, usage=usage, **payload)


class BaseProvider:
    """One attempt per ``run``. Subclasses implement ``info`` and ``_answer``.

    ``retry_after`` holds the wait in seconds the last failed attempt was told
    to observe, or None.
    """

    delivery = Delivery.LIVE
    retry_after: float | None = None

    def info(self, task: Task) -> ProviderInfo:
        raise NotImplementedError

    def _answer(self, request: TaskRequest) -> Answer:
        raise NotImplementedError

    def run(self, request: TaskRequest) -> EvidenceResult:
        info = self.info(request.task)
        started_at = datetime.now(timezone.utc)
        clock = time.monotonic()
        self.retry_after = None
        try:
            answer = self._answer(request)
        except Failure as failure:
            self.retry_after = failure.retry_after
            usage = failure.usage or (LOCAL_USAGE if info.endpoint is None else NOT_REPORTED)
            status = failure.state
            payload = {
                'error': ProviderError(category=failure.category, message=failure.message,
                                       http_status=failure.http_status),
                'review_required': status == WorkState.INVALID,
                'raw_artifact_ref': failure.raw_artifact_ref,
            }
        else:
            usage = answer.usage
            status = WorkState.SUCCEEDED
            payload = {
                'claims': answer.claims, 'classifications': answer.classifications,
                'summary': answer.summary, 'raw_artifact_ref': answer.raw_artifact_ref,
                'review_required': (any(c.review_required for c in answer.classifications)
                                    or any(c.status == 'conflicting' for c in answer.claims)),
            }
        return envelope(request, info, status=status, delivery=self.delivery, attempts=1,
                        started_at=started_at, elapsed_ms=round((time.monotonic() - clock) * 1000),
                        usage=usage, **payload)
