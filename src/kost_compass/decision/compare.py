"""Gates, groups, sorting, Pareto set, thresholds, attendance tie and sensitivity grid."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from fractions import Fraction
from itertools import chain
from math import ceil, floor

from ..contracts import (
    CONTRACT_VERSION, Assessment, AssessmentStatus, Assumption, AttendanceTie, AvailabilityState, Cadence, Commute,
    ComparisonResult, ContractError, CostThreshold, DataKind, Dominance, EvidenceStatus, FieldError, GateName,
    GateOutcome, GateResult, LedgerLine, LedgerMonth, Objective, OfferBundle, Reason, Scenario, SensitivityPoint,
    ThresholdKind, TieKind, UnknownCost,
)
from . import text
from .ledger import Cause, Ledger, Line, Money, Total, build_ledger, rounded, total
from .resolve import Fact, Resolved, resolve
from .text import Finding

SERVICE_VERSIONS = {'decision': '1.0'}


# --- Gates ----------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class _Evaluation:
    """Everything that decides an offer's group and position, before records are written."""

    resolved: Resolved
    ledger: Ledger
    gates: tuple[GateResult, ...]
    failed: tuple[Finding, ...]
    unresolved: tuple[Finding, ...]
    objective: Money | None

    @property
    def offer_id(self) -> str:
        return self.resolved.offer.offer_id

    @property
    def minutes(self) -> int | None:
        return self.resolved.journey.roundtrip_minutes if self.resolved.journey else None

    @property
    def status(self) -> AssessmentStatus:
        if self.failed:
            return AssessmentStatus.EXCLUDED
        return AssessmentStatus.REVIEW if self.unresolved else AssessmentStatus.ELIGIBLE

    @property
    def stay_cost(self) -> Money | None:
        """Total for the stay plus unavoidable rent after it."""
        horizon, beyond = self.ledger.horizon, self.ledger.beyond
        return horizon.lo + beyond.lo if horizon.known and beyond.known else None


def _open_outcome(statuses: Iterable[EvidenceStatus]) -> GateOutcome:
    return GateOutcome.CONFLICT if EvidenceStatus.CONFLICTING in statuses else GateOutcome.UNKNOWN


class _Gates:
    def __init__(self, resolved: Resolved, ledger: Ledger, scenario: Scenario):
        self.results: list[GateResult] = []
        self.failed: list[Finding] = []
        self.unresolved: list[Finding] = []
        self._amount(GateName.RECURRING_BUDGET, ledger.recurring, scenario.recurring_budget_idr)
        self._amount(GateName.MOVE_IN_CASH, ledger.due_at_signing, scenario.move_in_limit_idr)
        self._commitment(resolved, scenario)
        self._facilities(resolved, scenario)
        self._freshness(resolved.offer, scenario)
        self._commute(resolved, scenario)
        self._availability(resolved.availability, scenario)

    def _add(self, gate: GateName, outcome: GateOutcome, findings: Iterable[Finding] = (), *,
             item: str | None = None, observed: int | None = None, limit: int | None = None) -> None:
        self.results.append(GateResult(gate=gate, outcome=outcome, item=item, observed=observed, limit=limit))
        if outcome == GateOutcome.FAIL:
            self.failed += findings
        elif outcome in (GateOutcome.UNKNOWN, GateOutcome.CONFLICT):
            self.unresolved += findings

    def _amount(self, gate: GateName, amount: Total, limit: int | None) -> None:
        if limit is None:
            self._add(gate, GateOutcome.DISABLED)
        elif amount.lo > limit:
            least = rounded(amount.lo)
            self._add(gate, GateOutcome.FAIL, [text.over_limit(gate, least, limit, amount.known)],
                      observed=least, limit=limit)
        elif amount.hi is not None and amount.hi <= limit:
            self._add(gate, GateOutcome.PASS, observed=rounded(amount.lo) if amount.known else None, limit=limit)
        else:
            self._add(gate, _open_outcome([line.status for line in amount.open]),
                      [text.open_line(line, gate) for line in amount.open], limit=limit)

    def _commitment(self, resolved: Resolved, scenario: Scenario) -> None:
        gate, limit = GateName.COMMITMENT, scenario.max_commitment_months
        least, gaps = _term(resolved)
        if limit is None:
            if least > scenario.stay_months:
                self._add(gate, GateOutcome.UNKNOWN,
                          [text.commitment_beyond_stay(least, scenario.stay_months)], observed=least)
            else:
                self._add(gate, GateOutcome.DISABLED)
        elif least > limit:
            self._add(gate, GateOutcome.FAIL, [text.commitment_too_long(least, limit)], observed=least, limit=limit)
        elif gaps:
            self._add(gate, _open_outcome([fact.status for _, fact in gaps]),
                      [text.open_term(cause, fact.status) for cause, fact in gaps], limit=limit)
        else:
            self._add(gate, GateOutcome.PASS, observed=least, limit=limit)

    def _facilities(self, resolved: Resolved, scenario: Scenario) -> None:
        if not scenario.must_have:
            self._add(GateName.FACILITY, GateOutcome.DISABLED)
        for item in dict.fromkeys(scenario.must_have):
            fact = resolved.facilities[item]
            if fact.value:
                self._add(GateName.FACILITY, GateOutcome.PASS, item=item.value)
            else:
                outcome = GateOutcome.FAIL if fact.value is False else _open_outcome([fact.status])
                self._add(GateName.FACILITY, outcome, [text.facility(item, fact.value, fact.status)], item=item.value)

    def _freshness(self, offer: OfferBundle, scenario: Scenario) -> None:
        gate, limit = GateName.FRESHNESS, scenario.max_evidence_age_days
        if limit is None:
            return self._add(gate, GateOutcome.DISABLED)
        current = next(o for o in offer.observations if o.observation_id == offer.offer.observation_id)
        age = (scenario.as_of - current.observed_at).days  # whole days; negative for a future observation
        if age < 0:
            self._add(gate, GateOutcome.UNKNOWN, [text.freshness(None, limit)], limit=limit)
        elif age > limit:
            self._add(gate, GateOutcome.FAIL, [text.freshness(age, limit)], observed=age, limit=limit)
        else:
            self._add(gate, GateOutcome.PASS, observed=age, limit=limit)

    def _commute(self, resolved: Resolved, scenario: Scenario) -> None:
        gate, limit = GateName.COMMUTE_TIME, scenario.max_roundtrip_minutes
        if limit is None:
            return self._add(gate, GateOutcome.DISABLED)
        journey = resolved.journey
        minutes = journey.roundtrip_minutes if journey else None
        least = sum(leg or 0 for leg in journey.minutes) if journey else 0
        if not scenario.office_days_per_month and not any(scenario.schedule):
            self._add(gate, GateOutcome.PASS, observed=minutes, limit=limit)
        elif least > limit:  # one leg alone can prove it
            self._add(gate, GateOutcome.FAIL, [text.commute_too_long(least, limit, minutes is not None)],
                      observed=least, limit=limit)
        elif minutes is None:
            self._add(gate, GateOutcome.UNKNOWN, [text.commute_unknown(gate)], limit=limit)
        else:
            self._add(gate, GateOutcome.PASS, observed=minutes, limit=limit)

    def _availability(self, fact: Fact, scenario: Scenario) -> None:
        gate = GateName.AVAILABILITY
        if not scenario.require_advertised_available:
            self._add(gate, GateOutcome.DISABLED)
        elif fact.value == AvailabilityState.FULL:
            self._add(gate, GateOutcome.FAIL, [text.advertised_full()])
        elif fact.value == AvailabilityState.AVAILABLE:
            self._add(gate, GateOutcome.PASS)
        else:
            self._add(gate, _open_outcome([fact.status]), [text.availability_unknown(fact.status)])


def _term(resolved: Resolved) -> tuple[int, list[tuple[Cause, Fact]]]:
    """The longest known term in months, and the parts of it that are unresolved."""
    interval, commitment = resolved.interval, resolved.commitment
    gaps = []
    if commitment.value is None and commitment.status != EvidenceStatus.NOT_APPLICABLE:
        gaps.append((Cause.COMMITMENT, commitment))
    if interval.value is None:
        gaps.append((Cause.INTERVAL, interval))
    return max(interval.value or 0, commitment.value or 0), gaps


def _evaluate(resolved: Resolved, scenario: Scenario) -> _Evaluation:
    ledger = build_ledger(resolved, scenario.stay_months, scenario.office_days_per_month, scenario.schedule)
    gates = _Gates(resolved, ledger, scenario)
    result = _Evaluation(resolved, ledger, tuple(gates.results), tuple(gates.failed), tuple(gates.unresolved), None)
    if scenario.objective == Objective.RECURRING:
        objective = ledger.recurring.lo if ledger.recurring.known else None
    elif scenario.objective == Objective.HORIZON_AVERAGE:
        objective = result.stay_cost
    else:
        objective = result.minutes
    return replace(result, objective=objective)


# --- Groups ---------------------------------------------------------------

def _last_if_none(value: Money | None) -> tuple[bool, Money]:
    return (value is None, 0 if value is None else value)


@dataclass(frozen=True, slots=True)
class _Groups:
    eligible: list[_Evaluation]
    unranked: list[_Evaluation]
    review: list[_Evaluation]
    excluded: list[_Evaluation]


def _grouped(evaluations: Iterable[_Evaluation], objective: Objective) -> _Groups:
    groups = _Groups([], [], [], [])
    for item in evaluations:
        if item.status == AssessmentStatus.EXCLUDED:
            groups.excluded.append(item)
        elif item.status == AssessmentStatus.REVIEW:
            groups.review.append(item)
        else:
            (groups.unranked if item.objective is None else groups.eligible).append(item)

    def position(item: _Evaluation) -> tuple[object, ...]:
        recurring = item.ledger.recurring
        second = ((recurring.lo if recurring.known else None) if objective == Objective.FASTEST_COMMUTE
                  else item.minutes)
        return item.objective, _last_if_none(second), item.offer_id

    groups.eligible.sort(key=position)
    groups.unranked.sort(key=lambda item: item.offer_id)
    groups.review.sort(key=lambda item: (item.ledger.recurring.lo, item.offer_id))
    groups.excluded.sort(key=lambda item: item.offer_id)
    return groups


def _pareto(eligible: Sequence[_Evaluation]) -> tuple[tuple[str, ...], tuple[Dominance, ...]]:
    points = [(item.offer_id, item.stay_cost, item.minutes) for item in eligible]
    complete = [(offer_id, cost, minutes) for offer_id, cost, minutes in points
                if cost is not None and minutes is not None]
    efficient: set[tuple[Money, int]] = set()
    fastest: int | None = None
    for cost, minutes in sorted({(cost, minutes) for _, cost, minutes in complete}):
        if fastest is None or minutes < fastest:
            efficient.add((cost, minutes))
            fastest = minutes
    front = [point for point in complete if point[1:] in efficient]
    dominated = []
    for offer_id, cost, minutes in complete:
        if (cost, minutes) in efficient:
            continue
        better = next(p for p in front if p[1] <= cost and p[2] <= minutes)
        dominated.append(Dominance(offer_id=offer_id, by_offer_id=better[0], saves_idr=rounded(cost - better[1]),
                                   saves_minutes=minutes - better[2]))
    return tuple(point[0] for point in front), tuple(dominated)


# --- Records --------------------------------------------------------------

def _amount(value: Total) -> int | None:
    return rounded(value.lo) if value.known else None


def _threshold(ledger: Ledger, ceiling: Money) -> tuple[Money, tuple[Line, ...], ThresholdKind]:
    """What is left of ``ceiling`` for the unknown costs of an ordinary month."""
    unknown = ledger.recurring.open
    known = total(line for line in ledger.ordinary if line.known)
    return (ceiling - known.lo, unknown, ThresholdKind.SINGLE if len(unknown) == 1 else ThresholdKind.COMBINED)


def _budget_threshold(item: _Evaluation, scenario: Scenario) -> CostThreshold | None:
    budget = scenario.recurring_budget_idr
    if budget is None or item.ledger.recurring.known or item.failed:
        return None
    left, unknown, kind = _threshold(item.ledger, budget)
    amount = floor(left)
    return CostThreshold(
        offer_id=item.offer_id, against_offer_id=None, kind=kind, items=tuple(line.item for line in unknown),
        amount_idr=amount, inclusive=True,
        text=text.budget_threshold([line.category for line in unknown], amount, kind == ThresholdKind.COMBINED))


def _unknown_costs(resolved: Resolved, ledger: Ledger) -> tuple[UnknownCost, ...]:
    result: dict[str, UnknownCost] = {}
    for line in chain(ledger.ordinary, ledger.one_time, *(month.lines for month in ledger.months)):
        if line.known or line.cause not in (None, Cause.INTERVAL) or line.item in result:
            continue
        cost = resolved.costs.get(line.item)
        if cost and not cost.known and line.cause is None:
            cadence, lo, hi = cost.cadence, cost.lo, cost.hi
        else:
            cadence, lo, hi = Cadence.MONTHLY, line.lo, line.hi  # type: ignore[assignment]
        result[line.item] = UnknownCost(
            item=line.item, category=line.category, cadence=cadence, status=_line_status(line),
            min_idr=rounded(lo) or None, max_idr=None if hi is None else rounded(hi))
    return tuple(result.values())


def _line_status(line: Line) -> EvidenceStatus:
    """A line without an exact amount is unknown even when its range was observed."""
    return line.status if line.known or line.status == EvidenceStatus.CONFLICTING else EvidenceStatus.UNKNOWN


def _distinct(findings: Iterable[Finding], seen: set[str]) -> list[Finding]:
    """Drop findings whose message is already shown. ``seen`` is updated."""
    result = []
    for finding in findings:
        if finding.reason.message not in seen:
            seen.add(finding.reason.message)
            result.append(finding)
    return result


def _information(item: _Evaluation, scenario: Scenario) -> list[Finding]:
    resolved, ledger = item.resolved, item.ledger
    found = []
    promo: dict[str, list[tuple[int, Line]]] = {}
    for number, month in enumerate(ledger.months, 1):
        rent = month.lines[0]
        if rent.category == 'promo_rent' and rent.known:
            promo.setdefault(rent.item, []).append((number, rent))
    found += [text.promo_applied(uses[0][0], uses[-1][0], rounded(uses[0][1].lo)) for uses in promo.values()]
    if resolved.interval.value is not None and resolved.interval.value > 1:
        found.append(text.upfront_prepayment(resolved.interval.value, _amount(ledger.first_rent)))
    if ledger.beyond.lo > 0:
        found.append(text.rent_after_stay(rounded(ledger.beyond.lo), ledger.beyond.known))
    found += [text.assumption_applied(*used) for used in resolved.applied.values()]
    return found


def _explain(item: _Evaluation, scenario: Scenario) -> tuple[list[Finding], list[Finding]]:
    """What put the offer in its group, and what else the renter should know."""
    ledger = item.ledger
    seen: set[str] = set()
    if item.failed:
        reasons, others = list(item.failed), list(item.unresolved)
    elif item.unresolved:
        # Two payments can be open for the same reason under one gate.
        reasons, others = list(dict.fromkeys(item.unresolved)), []
    elif item.objective is None:
        if scenario.objective == Objective.RECURRING:
            gaps = [text.open_line(line) for line in ledger.recurring.open]
        elif scenario.objective == Objective.HORIZON_AVERAGE:
            gaps = [text.open_line(line) for line in ledger.horizon.open + ledger.beyond.open]
        else:
            gaps = [text.commute_unknown(None)]
        reasons, others = _distinct([text.objective_missing(), *gaps], seen), []
    else:
        reasons, others = [], []
    seen.update(finding.reason.message for finding in reasons)
    loose = dict.fromkeys(chain(ledger.recurring.open, ledger.due_at_signing.open, ledger.horizon.open,
                                ledger.beyond.open))
    others += [text.open_line(line) for line in loose]
    return reasons, _distinct(chain(others, _information(item, scenario)), seen)


def _assessment(item: _Evaluation, scenario: Scenario, scenario_hash: str) -> Assessment:
    resolved, ledger, journey = item.resolved, item.ledger, item.resolved.journey
    records: dict[Line, LedgerLine] = {}

    def written(lines: Iterable[Line]) -> tuple[LedgerLine, ...]:
        for line in (lines := tuple(lines)):
            if line not in records:
                records[line] = LedgerLine(
                    category=line.category, amount_idr=rounded(line.lo) if line.known else None,
                    status=_line_status(line), formula=line.formula, charge_id=line.charge_id,
                    claim_ids=tuple(dict.fromkeys(line.claim_ids)),
                    assumption_ids=tuple(dict.fromkeys(line.assumption_ids)))
        return tuple(records[line] for line in lines)

    ordinary, signing = written(ledger.ordinary), written(ledger.signing)
    months = tuple(LedgerMonth(
        month=number, office_days=month.days, expense_idr=_amount(month.expense),
        expense_known_min_idr=rounded(month.expense.lo), cash_out_idr=_amount(month.cash), lines=written(month.lines))
        for number, month in enumerate(ledger.months, 1))

    days, minutes = scenario.office_days_per_month, item.minutes
    travel = ledger.ordinary[-1]
    commute = Commute(
        route_id=journey.route_id if journey else None, mode=scenario.mode,
        quality=journey.quality if journey else None, roundtrip_minutes=minutes,
        roundtrip_cost_idr=journey.roundtrip_cost if journey else None,
        monthly_minutes=0 if days == 0 else None if minutes is None else minutes * days,
        monthly_cost_idr=rounded(travel.lo) if travel.known else None,
        straight_line_km=resolved.straight_line_km)

    reasons, flags = _explain(item, scenario)
    questions = () if item.failed else (f.question for f in chain(reasons, flags) if f.question)
    threshold = _budget_threshold(item, scenario)
    facts = (resolved.interval, resolved.commitment, resolved.availability, *resolved.facilities.values())
    claim_ids = dict.fromkeys(chain(
        *(line.claim_ids for line in records), journey.claim_ids if journey else (),
        *(fact.claim_ids for fact in facts)))
    least, gaps = _term(resolved)
    horizon = _amount(ledger.horizon)
    return Assessment(
        scenario_hash=scenario_hash, offer_id=item.offer_id, offer_version=resolved.offer.offer.version,
        status=item.status,
        recurring_idr=_amount(ledger.recurring), recurring_known_min_idr=rounded(ledger.recurring.lo),
        due_at_signing_idr=_amount(ledger.due_at_signing),
        due_at_signing_known_min_idr=rounded(ledger.due_at_signing.lo),
        stay_months=scenario.stay_months,
        horizon_total_idr=horizon, horizon_known_min_idr=rounded(ledger.horizon.lo),
        horizon_average_idr=(None if horizon is None
                             else rounded(Fraction(ledger.horizon.lo) / scenario.stay_months)),
        refundable_deposit_idr=_amount(ledger.refundable), beyond_stay_idr=_amount(ledger.beyond),
        commitment_months=None if gaps else least, commute=commute,
        ordinary_lines=ordinary, signing_lines=signing, months=months, gates=item.gates,
        reasons=_reasons(reasons), flags=_reasons(flags),
        unknown_costs=_unknown_costs(resolved, ledger),
        budget_threshold_idr=threshold.amount_idr if threshold else None,
        budget_threshold_kind=threshold.kind if threshold else None,
        budget_threshold_text=threshold.text if threshold else None,
        next_question=next(iter(questions), None),
        claim_ids=tuple(claim_ids), assumption_ids=tuple(resolved.applied), service_versions=SERVICE_VERSIONS)


def _reasons(findings: Iterable[Finding]) -> tuple[Reason, ...]:
    return tuple(finding.reason for finding in findings)


# --- Entry points ---------------------------------------------------------

def _check_offers(offers: Sequence[OfferBundle]) -> None:
    errors = []
    seen: set[str] = set()
    for i, offer in enumerate(offers):
        if offer.offer_id in seen:
            errors.append(FieldError(f'offers[{i}].offer.offer_id', 'duplicate_id',
                                     f'{offer.offer_id} appears more than once'))
        seen.add(offer.offer_id)
        if offer.data_kind != offers[0].data_kind:
            errors.append(FieldError(f'offers[{i}].data_kind', 'mixed_data_kinds',
                                     'synthetic and real offers cannot be compared'))
    if errors:
        raise ContractError(errors)


def compare_offers(offers: Sequence[OfferBundle], scenario: Scenario) -> ComparisonResult:
    _check_offers(offers)
    evaluations = [_evaluate(resolve(offer, scenario), scenario) for offer in offers]
    groups = _grouped(evaluations, scenario.objective)
    pareto, dominated = _pareto(groups.eligible)
    scenario_hash = scenario.scenario_hash
    applied = {assumption_id for item in evaluations for assumption_id in item.resolved.applied}

    def written(items: Iterable[_Evaluation]) -> tuple[Assessment, ...]:
        return tuple(_assessment(item, scenario, scenario_hash) for item in items)

    synthetic = DataKind.SYNTHETIC in (scenario.data_kind, *(offer.data_kind for offer in offers))
    return ComparisonResult(
        contract_version=CONTRACT_VERSION, data_kind=DataKind.SYNTHETIC if synthetic else DataKind.REAL,
        scenario_id=scenario.scenario_id, scenario_hash=scenario_hash, objective=scenario.objective,
        eligible=written(groups.eligible), unranked=written(groups.unranked), review=written(groups.review),
        excluded=written(groups.excluded), pareto_offer_ids=pareto, dominated=dominated,
        assumptions_applied=tuple(a for a in scenario.assumptions if a.assumption_id in applied))


def unknown_cost_threshold(offer: OfferBundle, scenario: Scenario, *,
                           against: OfferBundle | None = None) -> CostThreshold | None:
    item = _evaluate(resolve(offer, scenario), scenario)
    if against is None:
        return _budget_threshold(item, scenario)
    if offer.data_kind != against.data_kind:
        _check_offers((offer, against))
    rival = _evaluate(resolve(against, scenario), scenario).ledger.recurring
    if item.ledger.recurring.known or not rival.known:
        return None
    left, unknown, kind = _threshold(item.ledger, rival.lo)
    if left <= 0:
        return None  # not cheaper even when the unknown cost is zero
    amount = ceil(left)  # below the next whole rupiah is below a fractional tie
    return CostThreshold(
        offer_id=offer.offer_id, against_offer_id=against.offer_id, kind=kind,
        items=tuple(line.item for line in unknown), amount_idr=amount, inclusive=False,
        text=text.rival_threshold([line.category for line in unknown], amount, kind == ThresholdKind.COMBINED,
                                  offer.offer_id, against.offer_id))


def attendance_tie(left: OfferBundle, right: OfferBundle, scenario: Scenario) -> AttendanceTie:
    """Cost is a straight line from one office day up. A travel pass that is not owed in a
    month without office days makes day zero cheaper than that line, so day zero is
    checked separately and ``cheaper_below`` is null when it disagrees with the line."""
    if scenario.objective == Objective.FASTEST_COMMUTE:
        raise ContractError([FieldError('scenario.objective', 'invalid_value',
                                        'an attendance tie needs a cost objective')])
    if left.data_kind != right.data_kind:
        _check_offers((left, right))

    def gaps() -> list[Money] | None:
        sides = [resolve(offer, scenario) for offer in (left, right)]
        result = []
        for days in (0, 1, 2):
            costs = []
            for side in sides:
                ledger = build_ledger(side, scenario.stay_months, days, (days,) * scenario.stay_months)
                parts = ((ledger.recurring,) if scenario.objective == Objective.RECURRING
                         else (ledger.horizon, ledger.beyond))
                if not all(part.known for part in parts):
                    return None
                costs.append(sum(part.lo for part in parts))
            result.append(costs[0] - costs[1])
        return result

    def cheaper(gap: Money) -> str | None:
        return None if gap == 0 else left.offer_id if gap < 0 else right.offer_id

    def tie(kind: TieKind, below: str | None = None, above: str | None = None,
            days: Fraction | None = None) -> AttendanceTie:
        return AttendanceTie(
            objective=scenario.objective, left_offer_id=left.offer_id, right_offer_id=right.offer_id, kind=kind,
            days_numerator=days.numerator if days is not None else None,
            days_denominator=days.denominator if days is not None else None,
            in_range=days is not None and 0 <= days <= 31, cheaper_below=below, cheaper_above=above)

    found = gaps()
    if found is None:
        return tie(TieKind.UNRESOLVED)
    at_zero, at_one, at_two = found
    slope = at_two - at_one
    start = at_one - slope  # where the line from one day up would begin
    if slope == 0:
        below = cheaper(at_zero)
        if start == 0:
            return tie(TieKind.IDENTICAL, below)
        return tie(TieKind.PARALLEL, below if below == cheaper(start) else None, cheaper(start))
    days = Fraction(-start) / slope
    below, above = cheaper(-slope), cheaper(slope)
    if at_zero != start and days > 0:
        actual = cheaper(at_zero)
        below = actual if days <= 1 or actual == below else None
    return tie(TieKind.CROSSING, below, above, days)


def sensitivity_grid(offers: Sequence[OfferBundle], scenario: Scenario, *,
                     office_days: Sequence[int],
                     assumption_sets: Sequence[Sequence[Assumption]] = ((),)) -> tuple[SensitivityPoint, ...]:
    _check_offers(offers)
    cases = []
    for extra in assumption_sets:
        targets = {(a.offer_id, a.field, a.key) for a in extra}
        kept = tuple(a for a in scenario.assumptions if (a.offer_id, a.field, a.key) not in targets)
        case = replace(scenario, office_days_by_month=None, assumptions=(*kept, *extra))
        cases.append((case, tuple(extra), [resolve(offer, case) for offer in offers]))
    points = []
    for days in office_days:
        for case, extra, resolved in cases:
            current = replace(case, office_days_per_month=days)
            evaluations = [_evaluate(item, current) for item in resolved]
            groups = _grouped(evaluations, scenario.objective)
            points.append(SensitivityPoint(
                office_days_per_month=days, assumptions=extra,
                recurring_idr={item.offer_id: _amount(item.ledger.recurring) for item in evaluations},
                eligible=tuple(item.offer_id for item in groups.eligible),
                unranked=tuple(item.offer_id for item in groups.unranked),
                review=tuple(item.offer_id for item in groups.review),
                excluded=tuple(item.offer_id for item in groups.excluded)))
    return tuple(points)
