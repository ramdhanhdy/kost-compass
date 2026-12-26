"""One offer as this renter sees it: observed facts with the scenario's assumptions applied.

Nothing here depends on attendance, so one resolved offer serves a whole sensitivity grid.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from typing import Any

from ..contracts import (
    Assumption, AssumptionField, AvailabilityState, Cadence, Charge, ChargeCategory, ClaimField, ContractError,
    CoordinatePrecision, DueAt, EvidenceStatus, FieldError, Legs, Location, OfferBundle, PromoEligibility,
    Refundability, RouteQuality, Scenario, TravelPass, Treatment,
)
from ..geo import haversine_km

UNRESOLVED = (EvidenceStatus.UNKNOWN, EvidenceStatus.CONFLICTING)
_RENTS = (ChargeCategory.RENT, ChargeCategory.PROMO_RENT)


@dataclass(frozen=True, slots=True)
class Cost:
    """A charge with bounds. ``hi`` null is unbounded; ``charge_id`` null means no charge record."""

    item: str
    charge_id: str | None
    category: ChargeCategory
    treatment: Treatment
    lo: int
    hi: int | None
    status: EvidenceStatus
    cadence: Cadence
    due_at: DueAt
    from_month: int = 1
    to_month: int | None = None
    included_in: str | None = None
    refundable: Refundability = Refundability.NOT_APPLICABLE
    eligibility: PromoEligibility | None = None
    claim_ids: tuple[str, ...] = ()
    assumption_ids: tuple[str, ...] = ()

    @property
    def known(self) -> bool:
        return self.lo == self.hi and self.status not in UNRESOLVED

    def covers(self, month: int) -> bool:
        return self.from_month <= month and (self.to_month is None or month <= self.to_month)


@dataclass(frozen=True, slots=True)
class Fact:
    """``value`` null is unresolved unless ``status`` is not_applicable."""

    value: Any
    status: EvidenceStatus
    claim_ids: tuple[str, ...] = ()
    assumption_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Journey:
    """The chosen route. Leg costs already exclude the legs a pass covers."""

    route_id: str | None
    quality: RouteQuality
    minutes: tuple[int | None, int | None]
    trip_costs: tuple[int | None, ...]
    travel_pass: TravelPass | None
    claim_ids: tuple[str, ...]
    cost_claim_ids: tuple[str, ...]
    cost_assumption_ids: tuple[str, ...]

    @property
    def roundtrip_minutes(self) -> int | None:
        outbound, back = self.minutes
        return None if outbound is None or back is None else outbound + back

    @property
    def roundtrip_cost(self) -> int | None:
        return None if None in self.trip_costs else sum(self.trip_costs)  # type: ignore[arg-type]


@dataclass(frozen=True, slots=True)
class Resolved:
    offer: OfferBundle
    costs: dict[str, Cost]
    interval: Fact
    commitment: Fact
    availability: Fact
    facilities: dict[str, Fact]
    journey: Journey | None
    straight_line_km: float | None
    applied: dict[str, tuple[Assumption, str | None]]  # by assumption ID, with the category or facility it set


class _Assumptions:
    """Offer-specific values win. Shared values only fill what is unresolved."""

    def __init__(self, scenario: Scenario, offer_id: str):
        self.own: dict[tuple[str, str | None], Assumption] = {}
        self.shared: dict[tuple[str, str | None], Assumption] = {}
        self.positions = {a.assumption_id: i for i, a in enumerate(scenario.assumptions)}
        for item in scenario.assumptions:
            if item.offer_id == offer_id:
                self.own[item.field, item.key] = item
            elif item.offer_id is None:
                self.shared[item.field, item.key] = item
        self.applied: dict[str, tuple[Assumption, str | None]] = {}

    def pick(self, field: AssumptionField, keys: Iterable[str | None], unresolved: bool,
             fits: Callable[[Any], bool] = lambda value: True) -> Assumption | None:
        keys = tuple(keys)
        for key in keys:
            if (field, key) in self.own:
                return self.own[field, key]
        if unresolved:
            for key in keys:
                found = self.shared.get((field, key))
                if found and fits(found.value):
                    return found
        return None

    def use(self, assumption: Assumption, item: str | None) -> str:
        self.applied[assumption.assumption_id] = (assumption, item)
        return assumption.assumption_id

    def fact(self, field: AssumptionField, key: str | None, observed: Fact, optional: bool = False) -> Fact:
        """``optional``: not_applicable is an answer, not a gap."""
        settled = observed.value is not None or (optional and observed.status == EvidenceStatus.NOT_APPLICABLE)
        found = self.pick(field, (key,), not settled)
        if found is None:
            return observed
        return Fact(found.value, EvidenceStatus.USER_ASSUMED, observed.claim_ids, (self.use(found, key),))

    def reject_ambiguous(self, costs: Iterable[Cost]) -> None:
        by_category: dict[str, list[Cost]] = {}
        for cost in costs:
            by_category.setdefault(cost.category, []).append(cost)
        errors = []
        for group, shared in ((self.own, False), (self.shared, True)):
            for (field, key), item in group.items():
                matches = by_category.get(key or '', []) if field.startswith('charge.') else []
                # A shared value that has nothing to fill cannot be ambiguous.
                if len(matches) > 1 and (not shared or any(_is_open(cost, field) for cost in matches)):
                    errors.append(FieldError(
                        f'scenario.assumptions[{self.positions[item.assumption_id]}].key', 'ambiguous_assumption',
                        f'{key} matches several charges; name a charge_id'))
        if errors:
            raise ContractError(errors)


def _is_open(cost: Cost, field: str) -> bool:
    if field == AssumptionField.CHARGE_AMOUNT:
        return not cost.known
    if field == AssumptionField.CHARGE_REFUNDABLE:
        return cost.refundable == Refundability.UNKNOWN
    return cost.eligibility == PromoEligibility.UNKNOWN


def _from_charge(charge: Charge) -> Cost:
    if charge.treatment in (Treatment.PAYABLE, Treatment.CAPPED) and charge.amount_idr is None:
        lo, hi = charge.amount_min_idr or 0, charge.amount_max_idr
    else:
        lo = hi = charge.amount_idr or 0  # included, free and not applicable add nothing
    return Cost(item=charge.charge_id, charge_id=charge.charge_id, category=charge.category,
                treatment=charge.treatment, lo=lo, hi=hi, status=charge.status, cadence=charge.cadence,
                due_at=charge.due_at, from_month=charge.from_month, to_month=charge.to_month,
                included_in=charge.included_in, refundable=charge.refundable,
                eligibility=charge.promo_eligibility, claim_ids=charge.claim_ids)


def _without_record(category: ChargeCategory) -> Cost:
    """An unknown amount for a category the offer says nothing about."""
    once = category in (ChargeCategory.DEPOSIT, ChargeCategory.SETUP_FEE)
    return Cost(item=category.value, charge_id=None, category=category, treatment=Treatment.PAYABLE, lo=0, hi=None,
                status=EvidenceStatus.UNKNOWN, cadence=Cadence.ONE_TIME if once else Cadence.MONTHLY,
                due_at=DueAt.SIGNING if once or category in _RENTS else DueAt.DURING_MONTH,
                refundable=(Refundability.UNKNOWN if category == ChargeCategory.DEPOSIT
                            else Refundability.NOT_APPLICABLE),
                eligibility=PromoEligibility.UNKNOWN if category == ChargeCategory.PROMO_RENT else None)


def _resolve_costs(offer: OfferBundle, scenario: Scenario, assumptions: _Assumptions) -> dict[str, Cost]:
    # A rent marked not applicable is a missing price, never a free room.
    costs = [_from_charge(charge) for charge in offer.offer.charges
             if not (charge.category in _RENTS and charge.treatment == Treatment.NOT_APPLICABLE)]
    assumptions.reject_ambiguous(costs)
    present = {cost.category for cost in costs}
    for category in ChargeCategory:
        if category in present:
            continue
        key = (AssumptionField.CHARGE_AMOUNT, category.value)
        # A shared promotion price must not invent a promotion for every offer.
        if category == ChargeCategory.PROMO_RENT:
            wanted = key in assumptions.own
        else:
            wanted = category in scenario.required_charges or key in assumptions.own or key in assumptions.shared
        if wanted:
            costs.append(_without_record(category))

    result = {}
    for cost in costs:
        keys = (cost.item, cost.category.value)

        def within(value: int, lo: int = cost.lo, hi: int | None = cost.hi) -> bool:
            return lo <= value and (hi is None or value <= hi)

        found = assumptions.pick(AssumptionField.CHARGE_AMOUNT, keys, not cost.known, within)
        if found:
            capped = cost.treatment == Treatment.CAPPED
            no_terms = cost.category == ChargeCategory.DEPOSIT and cost.refundable == Refundability.NOT_APPLICABLE
            cost = replace(cost, treatment=Treatment.CAPPED if capped else Treatment.PAYABLE, included_in=None,
                           lo=found.value, hi=found.value, status=EvidenceStatus.USER_ASSUMED,
                           refundable=Refundability.UNKNOWN if no_terms else cost.refundable,
                           assumption_ids=(assumptions.use(found, cost.category.value),))
        if cost.cadence == Cadence.ONE_TIME:
            found = assumptions.pick(AssumptionField.CHARGE_REFUNDABLE, keys,
                                     cost.refundable == Refundability.UNKNOWN)
            if found:
                cost = replace(cost, refundable=Refundability(found.value), assumption_ids=(
                    *cost.assumption_ids, assumptions.use(found, cost.category.value)))
        if cost.eligibility is not None:
            found = assumptions.pick(AssumptionField.PROMO_ELIGIBILITY, keys,
                                     cost.eligibility == PromoEligibility.UNKNOWN)
            if found:
                cost = replace(cost, eligibility=PromoEligibility(found.value), assumption_ids=(
                    *cost.assumption_ids, assumptions.use(found, cost.category.value)))
        result[cost.item] = cost
    return result


_LEG_FIELDS = (AssumptionField.OUTBOUND_MINUTES, AssumptionField.RETURN_MINUTES,
               AssumptionField.OUTBOUND_COST, AssumptionField.RETURN_COST)


def _resolve_journey(offer: OfferBundle, scenario: Scenario, assumptions: _Assumptions) -> Journey | None:
    matching = sorted((r for r in offer.routes if r.destination_id == scenario.destination.destination_id
                       and r.mode == scenario.mode), key=lambda r: r.route_id)
    route = max(matching, key=lambda r: r.retrieved_at) if matching else None
    legs = ([route.outbound_minutes, route.return_minutes, route.outbound_cost_idr, route.return_cost_idr]
            if route else [None] * 4)
    found = [assumptions.pick(field, (None,), value is None) for field, value in zip(_LEG_FIELDS, legs)]
    if route is None and None in found:
        return None
    for i, assumption in enumerate(found):
        if assumption:
            assumptions.use(assumption, None)
            legs[i] = assumption.value
    travel_pass = route.travel_pass if route else None
    covers = travel_pass.covers if travel_pass else None
    uncovered = [i for i, leg in ((2, Legs.OUTBOUND), (3, Legs.RETURN)) if covers not in (leg, Legs.BOTH)]
    claim_ids = route.claim_ids if route else ()
    minutes_claims = {c.claim_id for c in offer.claims if c.field == ClaimField.ROUNDTRIP_MINUTES}
    return Journey(
        route_id=route.route_id if route else None,
        quality=route.quality if route and not any(found) else RouteQuality.USER_ESTIMATE,
        minutes=(legs[0], legs[1]), trip_costs=tuple(legs[i] for i in uncovered), travel_pass=travel_pass,
        claim_ids=claim_ids, cost_claim_ids=tuple(c for c in claim_ids if c not in minutes_claims),
        cost_assumption_ids=tuple(found[i].assumption_id for i in uncovered if found[i]))  # type: ignore[union-attr]


def _straight_line_km(origin: Location | None, destination: Location | None) -> float | None:
    """Context only. An area centroid would suggest a precision it does not have."""
    exact = (CoordinatePrecision.PROPERTY, CoordinatePrecision.ADDRESS)
    if origin is None or destination is None or origin.precision not in exact or destination.precision not in exact:
        return None
    if origin.lat is None or origin.lon is None or destination.lat is None or destination.lon is None:
        return None
    return round(haversine_km(origin.lat, origin.lon, destination.lat, destination.lon), 3)


def resolve(offer: OfferBundle, scenario: Scenario) -> Resolved:
    assumptions = _Assumptions(scenario, offer.offer_id)
    terms = offer.offer
    observed = {fact.facility: Fact(fact.present, fact.status, fact.claim_ids)
                for fact in (offer.room_type.facilities if offer.room_type else ())}
    state = terms.availability.state
    return Resolved(
        offer=offer,
        costs=_resolve_costs(offer, scenario, assumptions),
        interval=assumptions.fact(AssumptionField.BILLING_INTERVAL, None, Fact(
            terms.billing_interval.months, terms.billing_interval.status, terms.billing_interval.claim_ids)),
        commitment=assumptions.fact(AssumptionField.MINIMUM_COMMITMENT, None, Fact(
            terms.minimum_commitment.months, terms.minimum_commitment.status,
            terms.minimum_commitment.claim_ids), optional=True),
        availability=assumptions.fact(AssumptionField.AVAILABILITY, None, Fact(
            None if state == AvailabilityState.UNKNOWN else state, terms.availability.status,
            terms.availability.claim_ids)),
        facilities={facility: assumptions.fact(AssumptionField.FACILITY_PRESENT, facility.value,
                                               observed.get(facility, Fact(None, EvidenceStatus.UNKNOWN)))
                    for facility in scenario.must_have},
        journey=_resolve_journey(offer, scenario, assumptions),
        straight_line_km=_straight_line_km(offer.location, scenario.destination.location),
        applied=assumptions.applied)
