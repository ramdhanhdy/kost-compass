"""Renter scenario, assumptions and comparison result records."""

from __future__ import annotations

import calendar
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from fractions import Fraction
from typing import Annotated, Any

from .base import (
    CONTRACT_VERSION, Count, FieldError, Idr, OfficeDays, Positive, Record, Scalar, _NonEmpty,
    _Range, text_digest,
)
from .enums import (
    AssessmentStatus, AssumptionField, AvailabilityState, Cadence, ChargeCategory, DataKind,
    EvidenceStatus, Facility, GateName, GateOutcome, Objective, PromoEligibility, ReasonCode,
    Refundability, RouteQuality, ThresholdKind, TieKind, TravelMode,
)
from .offers import Location, _duplicates

__all__ = [
    'Assessment', 'Assumption', 'AttendanceTie', 'Commute', 'ComparisonResult', 'CostThreshold',
    'Destination', 'Dominance', 'GateResult', 'LedgerLine', 'LedgerMonth', 'NextQuestion', 'Reason',
    'Scenario', 'SensitivityPoint', 'UncertaintyRange', 'UnknownCost',
]

# --- Scenario -------------------------------------------------------------

def _assumed_value_error(field: AssumptionField, value: Any) -> str | None:
    kinds: dict[AssumptionField, type[StrEnum]] = {
        AssumptionField.CHARGE_REFUNDABLE: Refundability,
        AssumptionField.PROMO_ELIGIBILITY: PromoEligibility,
        AssumptionField.AVAILABILITY: AvailabilityState,
    }
    if field == AssumptionField.FACILITY_PRESENT:
        return None if type(value) is bool else 'must be true or false'
    if field in kinds:
        choices = [c for c in kinds[field] if c not in ('unknown', 'not_applicable')]
        return None if value in choices else 'must be one of: ' + ', '.join(choices)
    low = 1 if field in (AssumptionField.BILLING_INTERVAL, AssumptionField.MINIMUM_COMMITMENT) else 0
    return None if type(value) is int and value >= low else f'must be an integer of at least {low}'


def _assumption_key_error(field: AssumptionField, key: str | None) -> str | None:
    if field == AssumptionField.FACILITY_PRESENT:
        return None if key in tuple(Facility) else 'must name a facility'
    if field.startswith('charge.'):
        return None if key is not None else 'must name a charge category or charge_id'
    return None if key is None else 'is not used for this field'


@dataclass(frozen=True, slots=True, kw_only=True)
class Assumption(Record):
    """A renter's value for one field. It never changes the stored observation.

    With ``offer_id`` it replaces the value for that offer. With ``offer_id`` null it
    only fills values that are unresolved. ``key`` is a charge category or charge_id
    for ``charge.*`` and a facility for ``facility.present``.
    """

    assumption_id: str
    offer_id: str | None
    field: AssumptionField
    key: str | None
    value: Scalar
    created_at: datetime
    note: str | None = None

    def _check(self) -> Iterator[FieldError]:
        problem = _assumption_key_error(self.field, self.key)
        if problem:
            yield FieldError('key', 'invalid_key', problem)
        problem = _assumed_value_error(self.field, self.value)
        if problem:
            yield FieldError('value', 'invalid_value', problem)


@dataclass(frozen=True, slots=True, kw_only=True)
class UncertaintyRange(Record):
    """A plausible range for a sensitivity grid. It has no probability attached."""

    offer_id: str | None
    field: AssumptionField
    key: str | None
    low: Count
    high: Count
    provenance: str

    def _check(self) -> Iterator[FieldError]:
        problem = _assumption_key_error(self.field, self.key)
        if problem:
            yield FieldError('key', 'invalid_key', problem)
        for name in ('low', 'high'):
            problem = _assumed_value_error(self.field, getattr(self, name))
            if problem:
                yield FieldError(name, 'invalid_value', problem)
        if self.high < self.low:
            yield FieldError('high', 'invalid_range', 'must not be below low')


@dataclass(frozen=True, slots=True, kw_only=True)
class Destination(Record):
    destination_id: str
    label: str
    location: Location | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class Scenario(Record):
    """One renter's question. A null limit switches that gate off."""

    contract_version: str
    scenario_id: str
    version: Positive
    data_kind: DataKind
    as_of: datetime
    stay_months: Annotated[int, _Range(1, 120)]
    office_days_per_month: OfficeDays
    destination: Destination
    mode: TravelMode
    recurring_budget_idr: Idr | None
    move_in_limit_idr: Idr | None
    max_roundtrip_minutes: Count | None
    must_have: tuple[Facility, ...] = ()
    objective: Objective = Objective.RECURRING
    office_days_by_month: tuple[OfficeDays, ...] | None = None
    move_in_date: date | None = None
    max_commitment_months: Positive | None = None
    max_evidence_age_days: Count | None = None
    require_advertised_available: bool = False
    required_charges: tuple[ChargeCategory, ...] = (
        ChargeCategory.RENT, ChargeCategory.DEPOSIT, ChargeCategory.ELECTRICITY, ChargeCategory.OTHER)
    assumptions: tuple[Assumption, ...] = ()
    uncertainty: tuple[UncertaintyRange, ...] = ()

    @property
    def schedule(self) -> tuple[int, ...]:
        """Office days for each month of the stay."""
        return self.office_days_by_month or (self.office_days_per_month,) * self.stay_months

    @property
    def scenario_hash(self) -> str:
        return text_digest(self.to_json())

    def _check(self) -> Iterator[FieldError]:
        if self.contract_version != CONTRACT_VERSION:
            yield FieldError('contract_version', 'unsupported_version', f'must be {CONTRACT_VERSION}')
        if self.office_days_by_month is not None and len(self.office_days_by_month) != self.stay_months:
            yield FieldError('office_days_by_month', 'wrong_length', 'needs one count for each month of the stay')
        elif self.move_in_date is not None:
            for i, days in enumerate(self.schedule):
                years, month = divmod(self.move_in_date.month - 1 + i, 12)
                if days > calendar.monthrange(self.move_in_date.year + years, month + 1)[1]:
                    path = 'office_days_per_month' if self.office_days_by_month is None else f'office_days_by_month[{i}]'
                    yield FieldError(path, 'out_of_range', f'is more than the days in month {i + 1} of the stay')
                    break
        if ChargeCategory.RENT not in self.required_charges:
            yield FieldError('required_charges', 'required', 'must include rent')
        yield from _duplicates('assumptions', 'assumption_id', [a.assumption_id for a in self.assumptions])
        seen: set[tuple[str | None, str, str | None]] = set()
        for i, item in enumerate(self.assumptions):
            target = (item.offer_id, item.field, item.key)
            if target in seen:
                yield FieldError(f'assumptions[{i}]', 'duplicate_target', 'another assumption sets the same value')
            seen.add(target)


# --- Comparison result ----------------------------------------------------

@dataclass(frozen=True, slots=True, kw_only=True)
class Reason(Record):
    """``message`` is ready to display in Indonesian. ``item`` is a charge category or facility."""

    code: ReasonCode
    message: str
    gate: GateName | None = None
    item: str | None = None
    amount_idr: Idr | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class GateResult(Record):
    """``observed`` and ``limit`` are in the gate's unit: IDR, months, days or minutes."""

    gate: GateName
    outcome: GateOutcome
    item: str | None = None
    observed: Count | None = None
    limit: Count | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class LedgerLine(Record):
    """One amount with its origin. Null is unknown. ``charge_id`` null is travel."""

    category: str
    amount_idr: Idr | None
    status: EvidenceStatus
    formula: str
    charge_id: str | None = None
    claim_ids: tuple[str, ...] = ()
    assumption_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class LedgerMonth(Record):
    month: Positive
    office_days: OfficeDays
    expense_idr: Idr | None
    expense_known_min_idr: Idr
    cash_out_idr: Idr | None
    lines: tuple[LedgerLine, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class Commute(Record):
    """Straight-line distance is context only and never satisfies the time gate."""

    route_id: str | None
    mode: TravelMode
    quality: RouteQuality | None
    roundtrip_minutes: Count | None
    roundtrip_cost_idr: Idr | None
    monthly_minutes: Count | None
    monthly_cost_idr: Idr | None
    straight_line_km: Annotated[float, _Range(0)] | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class UnknownCost(Record):
    """An unresolved cost. ``item`` is a charge_id, a missing category, or "travel"."""

    item: str
    category: str
    cadence: Cadence
    status: EvidenceStatus
    min_idr: Idr | None = None
    max_idr: Idr | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class NextQuestion(Record):
    item: str
    action: str
    question: str


@dataclass(frozen=True, slots=True, kw_only=True)
class Assessment(Record):
    scenario_hash: str
    offer_id: str
    offer_version: Positive
    status: AssessmentStatus
    recurring_idr: Idr | None
    recurring_known_min_idr: Idr
    due_at_signing_idr: Idr | None
    due_at_signing_known_min_idr: Idr
    stay_months: Positive
    horizon_total_idr: Idr | None
    horizon_known_min_idr: Idr
    horizon_average_idr: Idr | None
    refundable_deposit_idr: Idr | None
    beyond_stay_idr: Idr | None
    commitment_months: Positive | None
    commute: Commute
    ordinary_lines: tuple[LedgerLine, ...]
    signing_lines: tuple[LedgerLine, ...]
    months: tuple[LedgerMonth, ...]
    gates: tuple[GateResult, ...]
    reasons: tuple[Reason, ...]
    flags: tuple[Reason, ...]
    unknown_costs: tuple[UnknownCost, ...]
    budget_threshold_idr: Idr | None
    budget_threshold_kind: ThresholdKind | None
    budget_threshold_text: str | None
    next_question: NextQuestion | None
    claim_ids: tuple[str, ...]
    assumption_ids: tuple[str, ...]
    service_versions: dict[str, str]

    def _check(self) -> Iterator[FieldError]:
        if self.status != AssessmentStatus.ELIGIBLE and not self.reasons:
            yield FieldError('reasons', 'empty', f'{self.status} needs at least one reason')
        for total, known in (('recurring_idr', self.recurring_known_min_idr),
                             ('due_at_signing_idr', self.due_at_signing_known_min_idr),
                             ('horizon_total_idr', self.horizon_known_min_idr)):
            value = getattr(self, total)
            if value is not None and value != known:
                yield FieldError(total, 'inconsistent_total', 'an exact total must equal its known minimum')
        parts = (self.budget_threshold_idr, self.budget_threshold_kind, self.budget_threshold_text)
        if any(p is None for p in parts) and any(p is not None for p in parts):
            yield FieldError('budget_threshold_idr', 'inconsistent_threshold', 'amount, kind and text go together')
        if self.budget_threshold_idr is not None and self.recurring_idr is not None:
            yield FieldError('budget_threshold_idr', 'inconsistent_threshold', 'is only for an unknown recurring cost')


@dataclass(frozen=True, slots=True, kw_only=True)
class Dominance(Record):
    """``by_offer_id`` is no worse on both measures and better on at least one."""

    offer_id: str
    by_offer_id: str
    saves_idr: Idr
    saves_minutes: Count


@dataclass(frozen=True, slots=True, kw_only=True)
class ComparisonResult(Record):
    """The ``compare`` output. Every input offer is in exactly one of the four groups."""

    contract_version: str
    data_kind: DataKind
    scenario_id: str
    scenario_hash: str
    objective: Objective
    eligible: tuple[Assessment, ...]
    unranked: tuple[Assessment, ...]
    review: tuple[Assessment, ...]
    excluded: tuple[Assessment, ...]
    pareto_offer_ids: tuple[str, ...]
    dominated: tuple[Dominance, ...]
    assumptions_applied: tuple[Assumption, ...]

    def _check(self) -> Iterator[FieldError]:
        seen: set[str] = set()
        for group, status in (('eligible', AssessmentStatus.ELIGIBLE), ('unranked', AssessmentStatus.ELIGIBLE),
                              ('review', AssessmentStatus.REVIEW), ('excluded', AssessmentStatus.EXCLUDED)):
            for i, item in enumerate(getattr(self, group)):
                path = f'{group}[{i}]'
                if item.status != status:
                    yield FieldError(f'{path}.status', 'status_mismatch', f'must be {status}')
                if item.offer_id in seen:
                    yield FieldError(f'{path}.offer_id', 'duplicate_id', 'appears more than once')
                if item.scenario_hash != self.scenario_hash:
                    yield FieldError(f'{path}.scenario_hash', 'version_mismatch', 'must equal the result hash')
                seen.add(item.offer_id)


@dataclass(frozen=True, slots=True, kw_only=True)
class CostThreshold(Record):
    """Largest unknown cost that fits (``inclusive``) or the tie to stay below (not inclusive)."""

    offer_id: str
    against_offer_id: str | None
    kind: ThresholdKind
    items: Annotated[tuple[str, ...], _NonEmpty()]
    amount_idr: Idr
    inclusive: bool
    text: str


@dataclass(frozen=True, slots=True, kw_only=True)
class AttendanceTie(Record):
    """Office days per month at which two offers cost the same, as an exact fraction."""

    objective: Objective
    left_offer_id: str
    right_offer_id: str
    kind: TieKind
    days_numerator: int | None = None
    days_denominator: Positive | None = None
    in_range: bool = False
    cheaper_below: str | None = None
    cheaper_above: str | None = None

    @property
    def days(self) -> Fraction | None:
        if self.days_numerator is None or self.days_denominator is None:
            return None
        return Fraction(self.days_numerator, self.days_denominator)

    def _check(self) -> Iterator[FieldError]:
        if (self.kind == TieKind.CROSSING) != (self.days is not None):
            yield FieldError('days_numerator', 'status_mismatch', 'is required for a crossing and only then')


@dataclass(frozen=True, slots=True, kw_only=True)
class SensitivityPoint(Record):
    office_days_per_month: OfficeDays
    assumptions: tuple[Assumption, ...]
    recurring_idr: dict[str, Idr | None]
    eligible: tuple[str, ...]
    unranked: tuple[str, ...]
    review: tuple[str, ...]
    excluded: tuple[str, ...]

