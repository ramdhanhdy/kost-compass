"""Run one evidence task: replay, bounded retries, verification, storage."""

from __future__ import annotations

import random
import time
from collections.abc import Callable
from dataclasses import replace

from kost_compass.contracts import (EvidenceResult, Provider, ProviderError, ReplayMissError,
                                    Store, Task, TaskRequest, Usage, WorkState, replay_key)

from .providers.replay import ReplayProvider, cache_miss, rebind
from .reconcile import check_claims, check_summary, has_instructions

BACKOFF_SECONDS = 1.0
MAX_WAIT_SECONDS = 60.0


def run_task(request: TaskRequest, provider: Provider, *, store: Store | None = None,
             offline: bool = False, max_attempts: int = 3,
             sleep: Callable[[float], None] = time.sleep) -> EvidenceResult:
    """The validated result of one task. Provider failures come back in the envelope."""
    info = provider.info(request.task)
    if store is not None:
        try:
            return rebind(store.get_replay(replay_key(request, info)), request)
        except ReplayMissError:
            pass
    if offline and info.endpoint is not None and not isinstance(provider, ReplayProvider):
        return cache_miss(request, info)

    results = [provider.run(request)]
    while results[-1].status == WorkState.RETRYABLE and len(results) < max_attempts:
        asked = getattr(provider, 'retry_after', None) or 0
        if asked > MAX_WAIT_SECONDS:  # persistent throttling: stop, resume later
            break
        backoff = BACKOFF_SECONDS * 2 ** (len(results) - 1) * (1 + random.random() / 4)
        sleep(max(asked, backoff))
        results.append(provider.run(request))

    result = results[-1]
    if len(results) > 1:
        result = replace(result, attempts=sum(r.attempts for r in results),
                         started_at=results[0].started_at,
                         elapsed_ms=sum(r.elapsed_ms for r in results),
                         usage=_total([r.usage for r in results]))
    if result.delivery == 'cached_replay':
        return result
    result = _verified(result, request)
    if store is not None and result.status in (WorkState.SUCCEEDED, WorkState.INVALID):
        store.put_replay(result)
    return result


def _total(usages: list[Usage]) -> Usage:
    """Sums over attempts. A figure any attempt did not report is unknown."""
    def add(name):
        values = [getattr(u, name) for u in usages]
        return None if None in values else sum(values)

    cost = add('cost')
    last = usages[-1]
    return Usage(input_tokens=add('input_tokens'), output_tokens=add('output_tokens'), cost=cost,
                 currency=None if cost is None else last.currency,
                 cost_basis=None if cost is None else last.cost_basis,
                 billing_uncertain=any(u.billing_uncertain for u in usages))


def _verified(result: EvidenceResult, request: TaskRequest) -> EvidenceResult:
    if result.status != WorkState.SUCCEEDED:
        return result
    problem = None
    if result.task == Task.EXTRACT:
        problem = check_claims(result.claims, request)
    elif result.task == Task.SUMMARIZE:
        problem = check_summary(result.summary, request.claims)
    if problem:
        category, message = problem
        return replace(result, status=WorkState.INVALID, claims=(), summary=None,
                       review_required=True,
                       error=ProviderError(category=category, message=message))
    if request.text is not None and has_instructions(request.text.text):
        return replace(result, review_required=True)
    return result
