"""Cached replay: stored answers of another provider, never a new call."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone

from kost_compass.contracts import (Delivery, ErrorCategory, EvidenceResult, Provider,
                                    ProviderError, ProviderInfo, ReplayMissError, Store, Task,
                                    TaskRequest, WorkState, replay_key)

from .base import NOT_REPORTED, claim_id, envelope


def rebind(cached: EvidenceResult, request: TaskRequest) -> EvidenceResult:
    """A stored result, pointed at this request.

    The replay key covers the text, not who observed it, so identical text from
    another observation must not keep the first observation's identifiers.
    """
    claims, classifications = cached.claims, cached.classifications
    text = request.text
    if text is not None:
        claims = tuple(
            replace(c, observation_id=text.observation_id, subject_id=text.observation_id,
                    claim_id=claim_id(text.observation_id, c.field, c.evidence_ref.start,
                                      c.evidence_ref.end),
                    evidence_ref=replace(c.evidence_ref, text_id=text.text_id))
            for c in claims)
        classifications = tuple(
            c if c.evidence_ref is None
            else replace(c, evidence_ref=replace(c.evidence_ref, text_id=text.text_id))
            for c in classifications)
    return replace(cached, input_id=request.input_id, delivery=Delivery.CACHED_REPLAY,
                   claims=claims, classifications=classifications)


def cache_miss(request: TaskRequest, info: ProviderInfo) -> EvidenceResult:
    return envelope(
        request, info, status=WorkState.TERMINAL, delivery=Delivery.CACHED_REPLAY, attempts=0,
        started_at=datetime.now(timezone.utc), elapsed_ms=0, usage=NOT_REPORTED,
        error=ProviderError(category=ErrorCategory.CACHE_MISS,
                            message='no stored result for this input and configuration'))


class ReplayProvider:
    """Answers as ``source`` did, from ``store``. ``source.run`` is never called."""

    def __init__(self, source: Provider, store: Store):
        self._source = source
        self._store = store

    def info(self, task: Task) -> ProviderInfo:
        return self._source.info(task)

    def run(self, request: TaskRequest) -> EvidenceResult:
        info = self.info(request.task)
        try:
            cached = self._store.get_replay(replay_key(request, info))
        except ReplayMissError:
            return cache_miss(request, info)
        return rebind(cached, request)
