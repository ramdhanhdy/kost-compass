"""The review queue: what a person should look at first, and why."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import IntEnum

from kost_compass.contracts import (Assessment, AssessmentStatus, ChargeCategory, Claim,
                                    ClaimField, ClaimMethod, EvidenceResult, EvidenceStatus,
                                    GateName, ReviewAction, ReviewDecision, ValueBound)

from .reconcile import governing, has_instructions


class Priority(IntEnum):
    SHORTLIST = 0  # could change which offers are on the shortlist
    MANDATORY = 1  # a required cost is unresolved
    AMBIGUOUS = 2


ACTIONS = tuple(ReviewAction)


@dataclass(frozen=True, slots=True, kw_only=True)
class ReviewItem:
    """One thing to decide. ``claim_id`` is None when a whole provider answer failed."""

    priority: Priority
    reason: str  # conflicting, unknown, bound_only or a provider error category
    impact: str  # Indonesian, ready to show
    claim_id: str | None
    input_id: str | None
    observation_id: str | None
    field: ClaimField | None
    scope_label: str | None
    value: object
    alternatives: tuple[object, ...]
    quote: str | None  # redacted evidence
    method: ClaimMethod | None
    source_time: datetime | None
    deferred: bool = False
    actions: tuple[ReviewAction, ...] = ACTIONS


_IMPACT = {
    Priority.SHORTLIST: 'Bisa mengubah daftar pilihan',
    Priority.MANDATORY: 'Biaya wajib belum pasti',
    Priority.AMBIGUOUS: 'Keterangan belum jelas',
}

_CATEGORY_FIELDS = {
    ChargeCategory.RENT: (ClaimField.RENT_ORDINARY, ClaimField.BILLING_INTERVAL),
    ChargeCategory.PROMO_RENT: (ClaimField.RENT_PROMO, ClaimField.PROMO_MONTHS,
                                ClaimField.PROMO_ELIGIBILITY),
    ChargeCategory.DEPOSIT: (ClaimField.DEPOSIT, ClaimField.DEPOSIT_REFUNDABLE),
    ChargeCategory.ELECTRICITY: (ClaimField.ELECTRICITY_AMOUNT, ClaimField.ELECTRICITY_BILLING,
                                 ClaimField.ELECTRICITY_CAP_KWH),
    ChargeCategory.WATER: (ClaimField.WATER_AMOUNT, ClaimField.WATER_BILLING),
    ChargeCategory.INTERNET: (ClaimField.INTERNET_AMOUNT,),
    ChargeCategory.PARKING: (ClaimField.PARKING_AMOUNT,),
    ChargeCategory.SERVICE: (ClaimField.SERVICE_AMOUNT,),
    ChargeCategory.SETUP_FEE: (ClaimField.SETUP_FEE,),
    ChargeCategory.OTHER: (ClaimField.OTHER_MONTHLY,),
}
_GATE_FIELDS = {
    GateName.FACILITY: (ClaimField.FACILITY,),
    GateName.AVAILABILITY: (ClaimField.AVAILABILITY,),
    GateName.COMMITMENT: (ClaimField.MINIMUM_COMMITMENT, ClaimField.BILLING_INTERVAL),
    GateName.COMMUTE_TIME: (ClaimField.ROUNDTRIP_MINUTES,),
    GateName.MOVE_IN_CASH: (ClaimField.DEPOSIT, ClaimField.RENT_ORDINARY),
}
# The default required charges, as claim fields.
_MANDATORY = frozenset(field for category in (ChargeCategory.RENT, ChargeCategory.DEPOSIT,
                                             ChargeCategory.ELECTRICITY, ChargeCategory.OTHER)
                       for field in _CATEGORY_FIELDS[category])


def _deciding_fields(assessment: Assessment) -> set[ClaimField]:
    """Fields whose resolution could move this offer into or out of the shortlist."""
    fields: set[ClaimField] = set()
    if assessment.status == AssessmentStatus.REVIEW:
        for cost in assessment.unknown_costs:
            fields.update(_CATEGORY_FIELDS.get(cost.category, ()))
        for reason in assessment.reasons:
            fields.update(_GATE_FIELDS.get(reason.gate, ()))
    return fields


def _needs_own_item(result: EvidenceResult, texts: Mapping[str, str]) -> bool:
    """Whether a result is flagged for more than what its claim items show."""
    if not result.review_required:
        return False
    # Without a conflicting claim nothing else explains the flag. With one, only
    # the text tells whether it was also flagged for instructions.
    return (not any(c.status == EvidenceStatus.CONFLICTING for c in result.claims)
            or has_instructions(texts.get(result.input_id, '')))


def build_queue(claims: Sequence[Claim], *, assessments: Sequence[Assessment] = (),
                results: Sequence[EvidenceResult] = (),
                texts: Mapping[str, str] | None = None,
                observed_at: Mapping[str, datetime] | None = None,
                reviews: Mapping[str, ReviewDecision] | None = None) -> tuple[ReviewItem, ...]:
    """Items by priority; deferred ones last within theirs.

    ``reviews`` holds the latest decision per claim ID: accepted and corrected
    claims leave the queue. ``results`` adds answers that failed validation or
    were flagged. ``texts`` maps input ID to the redacted text that was sent; it
    is needed to see a flag on a result that also has conflicting claims.
    """
    texts = texts or {}
    observed_at = observed_at or {}
    reviews = reviews or {}
    deciding = [(a, _deciding_fields(a)) for a in assessments]
    items = []
    for claim in claims:
        decision = reviews.get(claim.claim_id)
        action = decision.action if decision else None
        if action in (ReviewAction.ACCEPT, ReviewAction.CORRECT):
            continue
        if action == ReviewAction.MARK_CONFLICTING or claim.status == EvidenceStatus.CONFLICTING:
            reason = 'conflicting'
        elif claim.status == EvidenceStatus.UNKNOWN:
            reason = 'unknown'
        elif claim.bound != ValueBound.EXACT:
            reason = 'bound_only'
        else:
            continue
        owners = [(a, fields) for a, fields in deciding
                  if claim.claim_id in a.claim_ids or a.offer_id == claim.subject_id]
        shortlisted = any(a.status == AssessmentStatus.ELIGIBLE for a, _ in owners)
        if (any(claim.field in fields for _, fields in owners)
                or (shortlisted and reason == 'conflicting' and claim.field in _MANDATORY)):
            priority = Priority.SHORTLIST
        elif claim.field in _MANDATORY:
            priority = Priority.MANDATORY
        else:
            priority = Priority.AMBIGUOUS
        others = governing([c for c in claims if c.subject_id == claim.subject_id],
                           claim.field, claim.scope_label)
        items.append(ReviewItem(
            priority=priority, reason=reason, impact=_IMPACT[priority], claim_id=claim.claim_id,
            input_id=None, observation_id=claim.observation_id, field=claim.field,
            scope_label=claim.scope_label, value=claim.normalized_value,
            alternatives=tuple(dict.fromkeys(
                c.normalized_value for c in others
                if c.claim_id != claim.claim_id and c.normalized_value not in
                (None, claim.normalized_value))),
            quote=claim.evidence_ref.quote, method=claim.method,
            source_time=observed_at.get(claim.observation_id),
            deferred=action == ReviewAction.DEFER))
    # A failed extraction leaves every requested cost of that input unresolved; a
    # flagged one may carry planted values as ordinary claims.
    for result in results:
        if not _needs_own_item(result, texts):
            continue
        observation_id = result.claims[0].observation_id if result.claims else None
        items.append(ReviewItem(
            priority=Priority.MANDATORY, reason=result.error.category if result.error else 'flagged',
            impact='Jawaban perlu diperiksa', claim_id=None, input_id=result.input_id,
            observation_id=observation_id, field=None, scope_label=None, value=None,
            alternatives=(), quote=None, method=None,
            source_time=observed_at.get(observation_id)))
    return tuple(sorted(items, key=lambda item: (item.priority, item.deferred)))
