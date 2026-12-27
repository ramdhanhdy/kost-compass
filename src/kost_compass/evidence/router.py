"""Vendor-agnostic two-tier evidence router, per-claim salvage & shadow benchmark runner.

Implements LLD 03 Part A and ADR 0003:
- Tier 1: Local deterministic scripts/rules ($0, synchronous, 100% coverage).
- Tier 2: Pluggable gap-only active provider (scaledown, exa, parallel, general, or 'none').
- Shadow mode: Optional side-by-side benchmark providers isolated from active serving claims.
- Safety invariants:
  1. Never request ``rent_ordinary`` or ``rent_promo`` from Tier 2 text providers.
  2. Disable Tier 2 ``classify`` for ``availability``; accept Tier 2 ``extract`` on
     ``availability`` ONLY if the cited quote names an explicit room noun
     (``kamar``, ``slot``, ``unit``).
  3. Trigger Tier 2 only when at least one trigger field is ``unknown`` after Tier 1,
     normalized body length >= 80 chars, ``has_instructions(text)`` is ``False``,
     ``replay_key`` is not cached, and provider spend is below ``ProviderBudget``.
  4. Apply ``partition_claims()`` per-claim salvage (persisting both verified and
     rejected claims under ``replay_key`` so bad spans are never re-billed) and
     ``check_summary()`` for summaries.
  5. Emit normalized row dicts matching ``raw.evidence_runs``, ``raw.extracted_claims``,
     ``raw.extracted_summaries``, and ``seeds/active_provider_routing.csv``.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from kost_compass.contracts import (
    Claim, ClaimField, ClaimMethod, Classification, ClassificationField, Delivery,
    ErrorCategory, EvidenceKind, EvidenceRef, EvidenceResult, EvidenceStatus, Provider,
    ProviderInfo, RedactedText, ReplayMissError, Store, Summary, Task, TaskRequest, Unit,
    ValueBound, WorkState, canonical_json, replay_key, text_digest,
)

from .providers.base import claim_id
from .providers.replay import rebind
from .providers.rules import RulesProvider
from .reconcile import (
    PartitionedClaims, RejectedClaim, check_summary, has_instructions, partition_claims,
)
from .rules import find_minimum_commitment
from .spans import CONFLICTING

BLOCKED_TIER2_FIELDS: frozenset[ClaimField] = frozenset({
    ClaimField.RENT_ORDINARY,
    ClaimField.RENT_PROMO,
})

BLOCKED_TIER2_CLASSIFY: frozenset[ClassificationField] = frozenset({
    ClassificationField.AVAILABILITY,
})

_ROOM_NOUN = re.compile(r'\b(?:kamar|kmr|slot|unit)\b', re.I)

LOGICAL_TO_CLAIM_FIELD: dict[str, ClaimField] = {
    'electricity_billing': ClaimField.ELECTRICITY_BILLING,
    'deposit': ClaimField.DEPOSIT,
    'minimum_commitment': ClaimField.MINIMUM_COMMITMENT,
    'private_bathroom': ClaimField.FACILITY,
    'facilities': ClaimField.FACILITY,
    'water_billing': ClaimField.WATER_BILLING,
    'availability': ClaimField.AVAILABILITY,
}

LOGICAL_TO_CLASSIFY_FIELD: dict[str, ClassificationField] = {
    'electricity_billing': ClassificationField.ELECTRICITY,
    'private_bathroom': ClassificationField.BATHROOM,
    'availability': ClassificationField.AVAILABILITY,
}

DEFAULT_TRIGGER_FIELDS: tuple[str, ...] = (
    'electricity_billing',
    'deposit',
    'minimum_commitment',
    'private_bathroom',
    'availability',
)


@dataclass(frozen=True, slots=True)
class ProviderBudget:
    """Per-provider USD spend caps and concurrency limit."""

    max_usd_per_run: Decimal
    max_usd_daily: Decimal
    max_concurrency: int = 4
    estimated_call_cost_usd: Decimal = Decimal('0')

    def __post_init__(self) -> None:
        if self.max_usd_per_run < 0 or self.max_usd_daily < 0:
            raise ValueError('budget USD caps must be non-negative')
        if self.estimated_call_cost_usd < 0:
            raise ValueError('estimated_call_cost_usd must be non-negative')
        if self.max_concurrency < 1:
            raise ValueError('max_concurrency must be at least 1')


@dataclass(frozen=True, slots=True)
class FieldRoute:
    """Declarative routing for one logical field or task."""

    task: Task
    field: str
    tier_1: str = 'rules'
    tier_2: str = 'none'
    shadow_providers: tuple[str, ...] = ()
    min_confidence: float = 0.90
    tier_2_task: Task | None = None

    def __post_init__(self) -> None:
        if self.field in ('rent_ordinary', 'rent_promo'):
            if self.tier_2 != 'none' or self.shadow_providers:
                raise ValueError(
                    f'{self.field} is blocked from Tier 2 and shadow text providers'
                )
        effective_t2 = self.tier_2_task or self.task
        if self.field == 'availability' and effective_t2 == Task.CLASSIFY and (
            self.tier_2 != 'none' or self.shadow_providers
        ):
            raise ValueError('Tier 2 classify is disabled for availability')


@dataclass(frozen=True, slots=True)
class TaskRouteConfig:
    """Declarative routing matrix across high-impact fields, summary, and provider budgets."""

    routes: dict[str, FieldRoute]
    min_text_length: int = 80
    budgets: dict[str, ProviderBudget] = field(default_factory=dict)
    policy_scope: str = 'production'
    shadow_on_gaps_only: bool = False

    def __post_init__(self) -> None:
        for name, route in self.routes.items():
            if name in ('rent_ordinary', 'rent_promo') and (
                route.tier_2 != 'none' or route.shadow_providers
            ):
                raise ValueError(f'{name} is blocked from Tier 2 text providers')

    @classmethod
    def default(
        cls,
        *,
        tier_2: str = 'none',
        summarize_tier_2: str = 'none',
        shadow_providers: tuple[str, ...] = (),
        summarize_shadow_providers: tuple[str, ...] = (),
        budgets: Mapping[str, ProviderBudget] | None = None,
        min_text_length: int = 80,
        policy_scope: str = 'production',
        shadow_on_gaps_only: bool = False,
        overrides: Mapping[str, FieldRoute] | None = None,
    ) -> TaskRouteConfig:
        routes: dict[str, FieldRoute] = {
            'electricity_billing': FieldRoute(
                task=Task.EXTRACT,
                field='electricity_billing',
                tier_1='rules',
                tier_2=tier_2,
                shadow_providers=shadow_providers,
            ),
            'deposit': FieldRoute(
                task=Task.EXTRACT,
                field='deposit',
                tier_1='rules',
                tier_2=tier_2,
                shadow_providers=shadow_providers,
            ),
            'minimum_commitment': FieldRoute(
                task=Task.EXTRACT,
                field='minimum_commitment',
                tier_1='rules',
                tier_2=tier_2,
                shadow_providers=shadow_providers,
            ),
            'private_bathroom': FieldRoute(
                task=Task.EXTRACT,
                field='private_bathroom',
                tier_1='rules',
                tier_2=tier_2,
                shadow_providers=shadow_providers,
            ),
            'water_billing': FieldRoute(task=Task.EXTRACT, field='water_billing'),
            'availability': FieldRoute(
                task=Task.EXTRACT,
                field='availability',
                tier_1='rules',
                tier_2=tier_2,
                shadow_providers=shadow_providers,
            ),
            'summarize': FieldRoute(
                task=Task.SUMMARIZE,
                field='summarize',
                tier_1='template_summary',
                tier_2=summarize_tier_2,
                shadow_providers=summarize_shadow_providers,
            ),
        }
        if overrides:
            routes.update(overrides)
        return cls(
            routes=routes,
            min_text_length=min_text_length,
            budgets=dict(budgets or {}),
            policy_scope=policy_scope,
            shadow_on_gaps_only=shadow_on_gaps_only,
        )

    def active_routing_seed_rows(
        self,
        providers: Mapping[str, Provider],
    ) -> list[dict[str, Any]]:
        """Build ``seeds/active_provider_routing.csv`` rows (active providers only; never shadow)."""
        rows: list[dict[str, Any]] = []
        for name, route in self.routes.items():
            t1_provider = providers.get(route.tier_1) or providers.get('rules')
            t1_version = _provider_version(t1_provider.info(route.task)) if t1_provider else 'rules-2'
            rows.append({
                'task': route.task.value,
                'field': name,
                'tier': 1,
                'active_provider': route.tier_1,
                'active_version': t1_version,
                'min_confidence': None,
            })
            if route.tier_2 and route.tier_2 != 'none':
                t2_task = route.tier_2_task or route.task
                t2_provider = providers.get(route.tier_2)
                t2_version = _provider_version(t2_provider.info(t2_task)) if t2_provider else 'unregistered'
                rows.append({
                    'task': t2_task.value,
                    'field': name,
                    'tier': 2,
                    'active_provider': route.tier_2,
                    'active_version': t2_version,
                    'min_confidence': route.min_confidence if t2_task == Task.CLASSIFY else None,
                })
        return rows


@dataclass(frozen=True, slots=True)
class _CachedSalvagedRun:
    result: EvidenceResult
    accepted_claims: tuple[Claim, ...] = ()
    rejected_claims: tuple[RejectedClaim, ...] = ()
    accepted_classifications: tuple[Classification, ...] = ()
    rejected_classifications: tuple[tuple[Classification, str], ...] = ()
    summary_verified: bool | None = None
    summary_rejection_code: str | None = None


@dataclass(frozen=True, slots=True)
class RoutedItemResult:
    """Per-input routing output separating active serving evidence from shadow benchmarks."""

    input_id: str
    text_sha256: str
    has_instructions: bool
    tier2_triggered: bool
    tier2_skip_reason: str | None
    active_claims: tuple[Claim, ...]
    shadow_claims: dict[str, tuple[Claim, ...]]
    active_summary: Summary | None
    shadow_summaries: dict[str, Summary | None]
    evidence_runs: tuple[dict[str, Any], ...]
    extracted_claims: tuple[dict[str, Any], ...]
    extracted_summaries: tuple[dict[str, Any], ...]


@dataclass(frozen=True, slots=True)
class RouterBatchResult:
    """Batch output ready for loading into ``raw.*`` warehouse tables."""

    items: tuple[RoutedItemResult, ...]
    evidence_runs: tuple[dict[str, Any], ...]
    extracted_claims: tuple[dict[str, Any], ...]
    extracted_summaries: tuple[dict[str, Any], ...]
    active_routing_rows: tuple[dict[str, Any], ...]
    run_spend_usd: dict[str, Decimal]
    daily_spend_usd: dict[str, Decimal]
    budget_exhausted_providers: frozenset[str]


def _provider_version(info: ProviderInfo) -> str:
    if info.model_version:
        return f'{info.prompt_version}:{info.model_version}'
    return info.prompt_version


def _sql_delivery(delivery: Delivery) -> str:
    if delivery == Delivery.LIVE:
        return 'remote'
    return delivery.value


def _evidence_run_row(result: EvidenceResult) -> dict[str, Any]:
    return {
        'replay_key': result.replay_key,
        'task': result.task.value,
        'input_id': result.input_id,
        'input_digest': result.input_digest,
        'provider': result.provider.provider,
        'model': result.provider.model,
        'provider_version': _provider_version(result.provider),
        'prompt_digest': result.provider.prompt_digest,
        'schema_digest': result.provider.schema_digest,
        'delivery': _sql_delivery(result.delivery),
        'status': result.status.value,
        'attempts': result.attempts,
        'elapsed_ms': result.elapsed_ms,
        'input_tokens': result.usage.input_tokens,
        'output_tokens': result.usage.output_tokens,
        'cost_usd': result.usage.cost,
        'billing_uncertain': result.usage.billing_uncertain,
        'review_required': result.review_required,
        'error_category': result.error.category.value if result.error else None,
        'error_message': result.error.message if result.error else None,
        'raw_artifact_uri': result.raw_artifact_ref,
        'executed_at': result.started_at.isoformat(),
    }


def _claim_uid(replay_key_val: str, field_name: str, span_start: int | None, span_end: int | None) -> str:
    return text_digest(canonical_json({
        'replay_key': replay_key_val,
        'field': field_name,
        'span_start': span_start,
        'span_end': span_end,
    }))


def _extracted_claim_row(
    result: EvidenceResult,
    text: RedactedText,
    claim: Claim,
    *,
    span_verified: bool,
    rejection_code: str | None,
    flagged_instructions: bool,
) -> dict[str, Any]:
    ref = claim.evidence_ref
    return {
        'claim_uid': _claim_uid(result.replay_key, claim.field.value, ref.start, ref.end),
        'replay_key': result.replay_key,
        'text_sha256': text.sha256,
        'provider': result.provider.provider,
        'provider_version': _provider_version(result.provider),
        'task': Task.EXTRACT.value,
        'field': claim.field.value,
        'raw_quote': ref.quote,
        'span_start': ref.start,
        'span_end': ref.end,
        'normalized_value': claim.normalized_value,
        'unit': claim.unit.value,
        'value_bound': claim.bound.value,
        'confidence': claim.confidence,
        'probabilities': None,
        'span_verified': span_verified,
        'rejection_code': rejection_code,
        'has_instructions': flagged_instructions,
        'extracted_at': result.started_at.isoformat(),
    }


def _extracted_classification_row(
    result: EvidenceResult,
    text: RedactedText,
    classification: Classification,
    *,
    span_verified: bool,
    rejection_code: str | None,
    flagged_instructions: bool,
) -> dict[str, Any]:
    ref = classification.evidence_ref
    span_start = ref.start if ref else None
    span_end = ref.end if ref else None
    return {
        'claim_uid': _claim_uid(result.replay_key, f'classify:{classification.field.value}', span_start, span_end),
        'replay_key': result.replay_key,
        'text_sha256': text.sha256,
        'provider': result.provider.provider,
        'provider_version': _provider_version(result.provider),
        'task': Task.CLASSIFY.value,
        'field': classification.field.value,
        'raw_quote': ref.quote if ref else None,
        'span_start': span_start,
        'span_end': span_end,
        'normalized_value': classification.label,
        'unit': Unit.LABEL.value,
        'value_bound': ValueBound.EXACT.value,
        'confidence': classification.confidence,
        'probabilities': classification.probabilities,
        'span_verified': span_verified,
        'rejection_code': rejection_code,
        'has_instructions': flagged_instructions,
        'extracted_at': result.started_at.isoformat(),
    }


def _extracted_summary_row(
    result: EvidenceResult,
    summary: Summary,
    *,
    summary_verified: bool,
    rejection_code: str | None,
) -> dict[str, Any]:
    return {
        'replay_key': result.replay_key,
        'input_digest': result.input_digest,
        'provider': result.provider.provider,
        'provider_version': _provider_version(result.provider),
        'summary_text': summary.text,
        'claim_ids': list(summary.claim_ids),
        'from_template': summary.from_template,
        'summary_verified': summary_verified,
        'rejection_code': rejection_code,
        'extracted_at': result.started_at.isoformat(),
    }


def _supplement_tier1_minimum_commitment(
    text: RedactedText,
    existing: Sequence[Claim],
) -> tuple[Claim, ...]:
    """Attach local rule findings for ``minimum_commitment`` as verified TEXT_SPAN claims."""
    claims = list(existing)
    seen_ids = {c.claim_id for c in claims}
    for item in find_minimum_commitment(text.text):
        cid = claim_id(text.observation_id, ClaimField.MINIMUM_COMMITMENT, item.start, item.end)
        if cid in seen_ids:
            continue
        if item.status == CONFLICTING:
            status = EvidenceStatus.CONFLICTING
        elif item.value is None:
            status = EvidenceStatus.UNKNOWN
        else:
            status = EvidenceStatus.OBSERVED
        claims.append(Claim(
            claim_id=cid,
            observation_id=text.observation_id,
            subject_id=text.observation_id,
            field=ClaimField.MINIMUM_COMMITMENT,
            raw_value=item.quote,
            normalized_value=item.value,
            unit=Unit.MONTHS,
            status=status,
            bound=ValueBound.EXACT,
            evidence_ref=EvidenceRef(
                kind=EvidenceKind.TEXT_SPAN,
                sha256=text.sha256,
                text_id=text.text_id,
                start=item.start,
                end=item.end,
                quote=item.quote,
            ),
            method=ClaimMethod.RULE,
            scope_label=item.room,
        ))
        seen_ids.add(cid)
    return tuple(claims)


def _apply_tier2_guards(
    partitioned: PartitionedClaims,
) -> PartitionedClaims:
    """Apply hard Tier 2 safety guards on top of ``partition_claims``."""
    accepted: list[Claim] = []
    rejected: list[RejectedClaim] = list(partitioned.rejected)
    for claim in partitioned.accepted:
        if claim.field in BLOCKED_TIER2_FIELDS:
            rejected.append(RejectedClaim(
                claim=claim,
                category=ErrorCategory.POLICY_DENIED,
                message=f'{claim.field.value} is blocked from Tier 2 text providers',
            ))
            continue
        if claim.field == ClaimField.AVAILABILITY:
            quote = claim.evidence_ref.quote or ''
            if not _ROOM_NOUN.search(quote):
                rejected.append(RejectedClaim(
                    claim=claim,
                    category=ErrorCategory.SPAN_MISMATCH,
                    message='availability quote must name an explicit room noun (kamar, slot, unit)',
                ))
                continue
        accepted.append(claim)
    return PartitionedClaims(accepted=tuple(accepted), rejected=tuple(rejected))


def _rebind_claim(claim: Claim, text: RedactedText) -> Claim:
    return replace(
        claim,
        observation_id=text.observation_id,
        subject_id=text.observation_id,
        claim_id=claim_id(text.observation_id, claim.field, claim.evidence_ref.start, claim.evidence_ref.end),
        evidence_ref=replace(claim.evidence_ref, text_id=text.text_id),
    )


class EvidenceRouter:
    """Two-tier pluggable evidence router with replay cache, USD budget caps & shadow isolation."""

    def __init__(
        self,
        config: TaskRouteConfig,
        providers: Mapping[str, Provider] | None = None,
        *,
        store: Store | None = None,
        initial_daily_spend_usd: Mapping[str, Decimal] | None = None,
    ):
        self.config = config
        self.providers: dict[str, Provider] = {'rules': RulesProvider()}
        self.providers['template_summary'] = self.providers['rules']
        if providers:
            self.providers.update(providers)
        self._store = store
        self._salvage_cache: dict[str, _CachedSalvagedRun] = {}
        self._run_spend: dict[str, Decimal] = {}
        self._daily_spend: dict[str, Decimal] = dict(initial_daily_spend_usd or {})
        self._budget_exhausted: set[str] = set()
        self._semaphores: dict[str, threading.Semaphore] = {
            pid: threading.Semaphore(budget.max_concurrency)
            for pid, budget in config.budgets.items()
        }
        self._lock = threading.Lock()

    @property
    def run_spend_usd(self) -> dict[str, Decimal]:
        return dict(self._run_spend)

    @property
    def daily_spend_usd(self) -> dict[str, Decimal]:
        return dict(self._daily_spend)

    def reset_run_budget(self) -> None:
        self._run_spend.clear()
        self._budget_exhausted.clear()

    def _is_local(self, provider: Provider, task: Task) -> bool:
        info = provider.info(task)
        return info.endpoint is None or getattr(provider, 'delivery', None) == Delivery.LOCAL

    def _within_budget(self, provider_id: str, provider: Provider, task: Task) -> bool:
        if self._is_local(provider, task):
            return True
        budget = self.config.budgets.get(provider_id)
        if budget is None:
            return True
        with self._lock:
            run_spent = self._run_spend.get(provider_id, Decimal('0'))
            daily_spent = self._daily_spend.get(provider_id, Decimal('0'))
            est = budget.estimated_call_cost_usd
            if (
                budget.max_usd_per_run == 0
                or budget.max_usd_daily == 0
                or run_spent >= budget.max_usd_per_run
                or daily_spent >= budget.max_usd_daily
                or (est > 0 and (run_spent + est > budget.max_usd_per_run or daily_spent + est > budget.max_usd_daily))
            ):
                self._budget_exhausted.add(provider_id)
                return False
            return True

    def _record_spend(self, provider_id: str, result: EvidenceResult) -> None:
        if result.delivery == Delivery.CACHED_REPLAY:
            return
        cost = result.usage.cost
        if cost is None or cost <= 0:
            return
        with self._lock:
            self._run_spend[provider_id] = self._run_spend.get(provider_id, Decimal('0')) + cost
            self._daily_spend[provider_id] = self._daily_spend.get(provider_id, Decimal('0')) + cost

    def _execute_extract(
        self,
        provider_id: str,
        provider: Provider,
        request: TaskRequest,
        *,
        is_tier2: bool,
        flagged_instructions: bool,
    ) -> _CachedSalvagedRun | None:
        info = provider.info(Task.EXTRACT)
        rk = replay_key(request, info)
        cached = self._salvage_cache.get(rk)
        if cached is not None:
            rebound_result = rebind(cached.result, request)
            rebound_accepted = tuple(_rebind_claim(c, request.text) for c in cached.accepted_claims)
            rebound_rejected = tuple(
                RejectedClaim(
                    claim=_rebind_claim(r.claim, request.text),
                    category=r.category,
                    message=r.message,
                )
                for r in cached.rejected_claims
            )
            return _CachedSalvagedRun(
                result=rebound_result,
                accepted_claims=rebound_accepted,
                rejected_claims=rebound_rejected,
            )

        if self._store is not None:
            try:
                stored = self._store.get_replay(rk)
            except ReplayMissError:
                stored = None
            if stored is not None:
                rebound = rebind(stored, request)
                part = partition_claims(rebound.claims, request)
                if is_tier2:
                    part = _apply_tier2_guards(part)
                entry = _CachedSalvagedRun(
                    result=rebound,
                    accepted_claims=part.accepted,
                    rejected_claims=part.rejected,
                )
                self._salvage_cache[rk] = entry
                return entry

        if not self._within_budget(provider_id, provider, Task.EXTRACT):
            return None

        sem = None if self._is_local(provider, Task.EXTRACT) else self._semaphores.get(provider_id)
        if sem is not None:
            with sem:
                raw_result = provider.run(request)
        else:
            raw_result = provider.run(request)
        self._record_spend(provider_id, raw_result)

        claims = raw_result.claims
        if not is_tier2 and provider_id == 'rules' and ClaimField.MINIMUM_COMMITMENT in request.fields:
            claims = _supplement_tier1_minimum_commitment(request.text, claims)

        if raw_result.status == WorkState.SUCCEEDED:
            part = partition_claims(claims, request)
            if is_tier2:
                part = _apply_tier2_guards(part)
            review_needed = (
                raw_result.review_required
                or flagged_instructions
                or bool(part.rejected)
                or any(c.status == EvidenceStatus.CONFLICTING for c in part.accepted)
            )
            salvaged_result = replace(raw_result, claims=part.accepted, review_required=review_needed)
            entry = _CachedSalvagedRun(
                result=salvaged_result,
                accepted_claims=part.accepted,
                rejected_claims=part.rejected,
            )
        else:
            salvaged_result = (
                replace(raw_result, review_required=True) if flagged_instructions else raw_result
            )
            entry = _CachedSalvagedRun(result=salvaged_result)

        if salvaged_result.status in (WorkState.SUCCEEDED, WorkState.INVALID):
            self._salvage_cache[rk] = entry
            if self._store is not None:
                self._store.put_replay(salvaged_result)
        return entry

    def _execute_classify(
        self,
        provider_id: str,
        provider: Provider,
        request: TaskRequest,
        *,
        min_confidence: float,
        flagged_instructions: bool,
    ) -> _CachedSalvagedRun | None:
        safe_questions = tuple(q for q in request.questions if q not in BLOCKED_TIER2_CLASSIFY)
        if not safe_questions:
            return None
        safe_request = replace(request, questions=safe_questions)
        info = provider.info(Task.CLASSIFY)
        rk = replay_key(safe_request, info)
        cached = self._salvage_cache.get(rk)
        if cached is not None:
            return replace(cached, result=rebind(cached.result, safe_request))

        if not self._within_budget(provider_id, provider, Task.CLASSIFY):
            return None

        sem = None if self._is_local(provider, Task.CLASSIFY) else self._semaphores.get(provider_id)
        if sem is not None:
            with sem:
                raw_result = provider.run(safe_request)
        else:
            raw_result = provider.run(safe_request)
        self._record_spend(provider_id, raw_result)

        accepted: list[Classification] = []
        rejected: list[tuple[Classification, str]] = []
        if raw_result.status == WorkState.SUCCEEDED:
            for item in raw_result.classifications:
                if item.field in BLOCKED_TIER2_CLASSIFY:
                    rejected.append((item, ErrorCategory.POLICY_DENIED.value))
                elif item.confidence is None or item.confidence < min_confidence:
                    rejected.append((item, ErrorCategory.INVALID_CONFIDENCE.value))
                else:
                    accepted.append(item)
        final_result = (
            replace(raw_result, review_required=raw_result.review_required or flagged_instructions or bool(rejected))
        )
        entry = _CachedSalvagedRun(
            result=final_result,
            accepted_classifications=tuple(accepted),
            rejected_classifications=tuple(rejected),
        )
        if final_result.status in (WorkState.SUCCEEDED, WorkState.INVALID):
            self._salvage_cache[rk] = entry
        return entry

    def _execute_summarize(
        self,
        provider_id: str,
        provider: Provider,
        claims: tuple[Claim, ...],
        input_id: str,
    ) -> _CachedSalvagedRun | None:
        if not claims:
            return None
        request = TaskRequest(
            task=Task.SUMMARIZE,
            input_id=f'sum-{input_id}',
            policy_scope=self.config.policy_scope,
            claims=claims,
        )
        info = provider.info(Task.SUMMARIZE)
        rk = replay_key(request, info)
        cached = self._salvage_cache.get(rk)
        if cached is not None:
            return replace(cached, result=rebind(cached.result, request))

        if not self._within_budget(provider_id, provider, Task.SUMMARIZE):
            return None

        sem = None if self._is_local(provider, Task.SUMMARIZE) else self._semaphores.get(provider_id)
        if sem is not None:
            with sem:
                raw_result = provider.run(request)
        else:
            raw_result = provider.run(request)
        self._record_spend(provider_id, raw_result)

        verified: bool | None = None
        rej_code: str | None = None
        final_result = raw_result
        if raw_result.status == WorkState.SUCCEEDED and raw_result.summary is not None:
            problem = check_summary(raw_result.summary, claims)
            if problem is None:
                verified = True
            else:
                verified = False
                rej_code = problem[0].value
                final_result = replace(raw_result, review_required=True)

        entry = _CachedSalvagedRun(
            result=final_result,
            summary_verified=verified,
            summary_rejection_code=rej_code,
        )
        if final_result.status in (WorkState.SUCCEEDED, WorkState.INVALID):
            self._salvage_cache[rk] = entry
        return entry

    def _append_extract_rows(
        self,
        entry: _CachedSalvagedRun,
        text: RedactedText,
        flagged: bool,
        run_rows: list[dict[str, Any]],
        claim_rows: list[dict[str, Any]],
    ) -> None:
        run_rows.append(_evidence_run_row(entry.result))
        for claim in entry.accepted_claims:
            claim_rows.append(_extracted_claim_row(
                entry.result, text, claim,
                span_verified=True, rejection_code=None, flagged_instructions=flagged,
            ))
        for rej in entry.rejected_claims:
            claim_rows.append(_extracted_claim_row(
                entry.result, text, rej.claim,
                span_verified=False, rejection_code=rej.category.value, flagged_instructions=flagged,
            ))

    def _append_classify_rows(
        self,
        entry: _CachedSalvagedRun,
        text: RedactedText,
        flagged: bool,
        run_rows: list[dict[str, Any]],
        claim_rows: list[dict[str, Any]],
    ) -> None:
        run_rows.append(_evidence_run_row(entry.result))
        for item in entry.accepted_classifications:
            claim_rows.append(_extracted_classification_row(
                entry.result, text, item,
                span_verified=True, rejection_code=None, flagged_instructions=flagged,
            ))
        for item, code in entry.rejected_classifications:
            claim_rows.append(_extracted_classification_row(
                entry.result, text, item,
                span_verified=False, rejection_code=code, flagged_instructions=flagged,
            ))

    def route_text(self, text: RedactedText) -> RoutedItemResult:
        """Route one ``RedactedText`` through Tier 1, gated Tier 2, shadow providers & summary."""
        flagged = has_instructions(text.text)
        normalized_len = len(' '.join(text.text.split()))
        run_rows: list[dict[str, Any]] = []
        claim_rows: list[dict[str, Any]] = []
        summary_rows: list[dict[str, Any]] = []

        # --- Tier 1: Local deterministic rules (always runs at $0) ----------
        extract_routes = {
            name: route for name, route in self.config.routes.items()
            if name in LOGICAL_TO_CLAIM_FIELD
        }
        tier1_fields = tuple(dict.fromkeys(
            LOGICAL_TO_CLAIM_FIELD[name] for name in extract_routes
        ))
        tier1_request = TaskRequest(
            task=Task.EXTRACT,
            input_id=text.text_id,
            policy_scope=self.config.policy_scope,
            text=text,
            fields=tier1_fields,
        )
        tier1_entry = self._execute_extract(
            'rules', self.providers['rules'], tier1_request,
            is_tier2=False, flagged_instructions=flagged,
        )
        assert tier1_entry is not None
        self._append_extract_rows(tier1_entry, text, flagged, run_rows, claim_rows)

        active_claims: list[Claim] = list(tier1_entry.accepted_claims)
        resolved_claim_fields = {
            c.field for c in tier1_entry.accepted_claims if c.normalized_value is not None
        }

        # --- Tier 2 gate evaluation -----------------------------------------
        unresolved_logical = [
            name for name in extract_routes
            if LOGICAL_TO_CLAIM_FIELD[name] not in resolved_claim_fields
        ]
        skip_reason: str | None = None
        if flagged:
            skip_reason = 'has_instructions'
        elif normalized_len < self.config.min_text_length:
            skip_reason = 'below_min_text_length'

        # Group active Tier 2 extract/classify requests per provider ID
        tier2_extract_by_provider: dict[str, list[ClaimField]] = {}
        tier2_classify_by_provider: dict[str, tuple[list[ClassificationField], float]] = {}
        if skip_reason is None:
            for name in unresolved_logical:
                route = extract_routes[name]
                if not route.tier_2 or route.tier_2 == 'none':
                    continue
                t2_task = route.tier_2_task or route.task
                if t2_task == Task.CLASSIFY:
                    cfield = LOGICAL_TO_CLASSIFY_FIELD.get(name)
                    if cfield and cfield not in BLOCKED_TIER2_CLASSIFY:
                        qs, min_c = tier2_classify_by_provider.get(route.tier_2, ([], route.min_confidence))
                        if cfield not in qs:
                            qs.append(cfield)
                        tier2_classify_by_provider[route.tier_2] = (qs, max(min_c, route.min_confidence))
                else:
                    cf = LOGICAL_TO_CLAIM_FIELD[name]
                    if cf not in BLOCKED_TIER2_FIELDS:
                        lst = tier2_extract_by_provider.setdefault(route.tier_2, [])
                        if cf not in lst:
                            lst.append(cf)

        tier2_triggered = False
        if skip_reason is None and not tier2_extract_by_provider and not tier2_classify_by_provider:
            skip_reason = 'no_tier2_gaps'

        for pid, fields in tier2_extract_by_provider.items():
            provider = self.providers.get(pid)
            if provider is None:
                continue
            t2_req = TaskRequest(
                task=Task.EXTRACT,
                input_id=text.text_id,
                policy_scope=self.config.policy_scope,
                text=text,
                fields=tuple(fields),
            )
            entry = self._execute_extract(
                pid, provider, t2_req, is_tier2=True, flagged_instructions=flagged,
            )
            if entry is None:
                skip_reason = 'budget_cap_reached'
                continue
            tier2_triggered = True
            self._append_extract_rows(entry, text, flagged, run_rows, claim_rows)
            active_claims.extend(entry.accepted_claims)

        for pid, (questions, min_c) in tier2_classify_by_provider.items():
            provider = self.providers.get(pid)
            if provider is None:
                continue
            t2_req = TaskRequest(
                task=Task.CLASSIFY,
                input_id=text.text_id,
                policy_scope=self.config.policy_scope,
                text=text,
                questions=tuple(questions),
            )
            entry = self._execute_classify(
                pid, provider, t2_req, min_confidence=min_c, flagged_instructions=flagged,
            )
            if entry is None:
                skip_reason = 'budget_cap_reached'
                continue
            tier2_triggered = True
            self._append_classify_rows(entry, text, flagged, run_rows, claim_rows)

        # --- Shadow benchmark providers (isolated from active_claims!) -------
        shadow_claims: dict[str, tuple[Claim, ...]] = {}
        if not flagged and normalized_len >= self.config.min_text_length:
            shadow_fields_by_provider: dict[str, list[ClaimField]] = {}
            target_names = unresolved_logical if self.config.shadow_on_gaps_only else list(extract_routes)
            for name in target_names:
                route = extract_routes[name]
                cf = LOGICAL_TO_CLAIM_FIELD[name]
                if cf in BLOCKED_TIER2_FIELDS:
                    continue
                for spid in route.shadow_providers:
                    if not spid or spid == 'none':
                        continue
                    lst = shadow_fields_by_provider.setdefault(spid, [])
                    if cf not in lst:
                        lst.append(cf)

            for spid, fields in shadow_fields_by_provider.items():
                provider = self.providers.get(spid)
                if provider is None:
                    continue
                s_req = TaskRequest(
                    task=Task.EXTRACT,
                    input_id=text.text_id,
                    policy_scope=self.config.policy_scope,
                    text=text,
                    fields=tuple(fields),
                )
                entry = self._execute_extract(
                    spid, provider, s_req, is_tier2=True, flagged_instructions=flagged,
                )
                if entry is None:
                    continue
                self._append_extract_rows(entry, text, flagged, run_rows, claim_rows)
                shadow_claims[spid] = entry.accepted_claims

        # --- Summarization (reads ONLY verified active claims, never raw prose)
        active_claims_tuple = tuple(active_claims)
        active_summary: Summary | None = None
        shadow_summaries: dict[str, Summary | None] = {}
        sum_route = self.config.routes.get('summarize')
        if sum_route is not None and active_claims_tuple:
            t1_sum_pid = sum_route.tier_1
            t1_sum_provider = self.providers.get(t1_sum_pid, self.providers['rules'])
            t1_sum_entry = self._execute_summarize(
                t1_sum_pid, t1_sum_provider, active_claims_tuple, text.text_id,
            )
            if t1_sum_entry is not None:
                run_rows.append(_evidence_run_row(t1_sum_entry.result))
                if t1_sum_entry.result.summary is not None:
                    summary_rows.append(_extracted_summary_row(
                        t1_sum_entry.result,
                        t1_sum_entry.result.summary,
                        summary_verified=bool(t1_sum_entry.summary_verified),
                        rejection_code=t1_sum_entry.summary_rejection_code,
                    ))
                    if t1_sum_entry.summary_verified:
                        active_summary = t1_sum_entry.result.summary

            if sum_route.tier_2 and sum_route.tier_2 != 'none' and not flagged:
                t2_sum_provider = self.providers.get(sum_route.tier_2)
                if t2_sum_provider is not None:
                    t2_sum_entry = self._execute_summarize(
                        sum_route.tier_2, t2_sum_provider, active_claims_tuple, text.text_id,
                    )
                    if t2_sum_entry is not None:
                        run_rows.append(_evidence_run_row(t2_sum_entry.result))
                        if t2_sum_entry.result.summary is not None:
                            summary_rows.append(_extracted_summary_row(
                                t2_sum_entry.result,
                                t2_sum_entry.result.summary,
                                summary_verified=bool(t2_sum_entry.summary_verified),
                                rejection_code=t2_sum_entry.summary_rejection_code,
                            ))
                            if t2_sum_entry.summary_verified:
                                active_summary = t2_sum_entry.result.summary

            if not flagged:
                for spid in sum_route.shadow_providers:
                    s_sum_provider = self.providers.get(spid)
                    if s_sum_provider is None:
                        continue
                    s_sum_entry = self._execute_summarize(
                        spid, s_sum_provider, active_claims_tuple, text.text_id,
                    )
                    if s_sum_entry is None:
                        continue
                    run_rows.append(_evidence_run_row(s_sum_entry.result))
                    if s_sum_entry.result.summary is not None:
                        summary_rows.append(_extracted_summary_row(
                            s_sum_entry.result,
                            s_sum_entry.result.summary,
                            summary_verified=bool(s_sum_entry.summary_verified),
                            rejection_code=s_sum_entry.summary_rejection_code,
                        ))
                        shadow_summaries[spid] = (
                            s_sum_entry.result.summary if s_sum_entry.summary_verified else None
                        )

        return RoutedItemResult(
            input_id=text.text_id,
            text_sha256=text.sha256,
            has_instructions=flagged,
            tier2_triggered=tier2_triggered,
            tier2_skip_reason=skip_reason,
            active_claims=active_claims_tuple,
            shadow_claims=shadow_claims,
            active_summary=active_summary,
            shadow_summaries=shadow_summaries,
            # The warehouse looks work up by ad text; ``replay_key`` already covers the exact request.
            evidence_runs=tuple(row | {'input_digest': text.sha256} for row in run_rows),
            extracted_claims=tuple(claim_rows),
            extracted_summaries=tuple(row | {'input_digest': text.sha256} for row in summary_rows),
        )

    def drain(self, texts: Sequence[RedactedText], *, reset_run_budget: bool = True) -> RouterBatchResult:
        """Process a batch of uncached enrichment texts into normalized warehouse rows."""
        if reset_run_budget:
            self.reset_run_budget()
        items: list[RoutedItemResult] = []
        all_runs: list[dict[str, Any]] = []
        all_claims: list[dict[str, Any]] = []
        all_summaries: list[dict[str, Any]] = []
        for text in texts:
            routed = self.route_text(text)
            items.append(routed)
            all_runs.extend(routed.evidence_runs)
            all_claims.extend(routed.extracted_claims)
            all_summaries.extend(routed.extracted_summaries)
        seed_rows = self.config.active_routing_seed_rows(self.providers)
        return RouterBatchResult(
            items=tuple(items),
            evidence_runs=tuple(all_runs),
            extracted_claims=tuple(all_claims),
            extracted_summaries=tuple(all_summaries),
            active_routing_rows=tuple(seed_rows),
            run_spend_usd=self.run_spend_usd,
            daily_spend_usd=self.daily_spend_usd,
            budget_exhausted_providers=frozenset(self._budget_exhausted),
        )


__all__ = [
    'BLOCKED_TIER2_CLASSIFY',
    'BLOCKED_TIER2_FIELDS',
    'DEFAULT_TRIGGER_FIELDS',
    'EvidenceRouter',
    'FieldRoute',
    'ProviderBudget',
    'RoutedItemResult',
    'RouterBatchResult',
    'TaskRouteConfig',
]
