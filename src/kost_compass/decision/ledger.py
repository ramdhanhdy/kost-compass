"""Payment and expense ledger with exact bounds.

Every amount is a range. It is known when both ends agree and its evidence is resolved.
Amounts stay ``int`` or ``Fraction``; ``rounded`` is applied only when a record is written.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, replace
from enum import Enum, auto
from fractions import Fraction
from itertools import chain, pairwise
from math import floor

from ..contracts import (
    Cadence, ChargeCategory, DueAt, EvidenceStatus, PromoEligibility, Refundability, Treatment,
)
from .resolve import UNRESOLVED, Cost, Resolved

TRAVEL = 'travel'
Money = int | Fraction


class Cause(Enum):
    """Why a line is open when the reason is not simply a missing amount."""

    PROMO_ELIGIBILITY = auto()
    PROMO_LENGTH = auto()
    INTERVAL = auto()
    COMMITMENT = auto()
    DUE_DATE = auto()
    REFUNDABILITY = auto()


@dataclass(frozen=True, slots=True)
class Line:
    item: str
    category: str
    charge_id: str | None
    lo: Money
    hi: Money | None
    status: EvidenceStatus
    formula: str
    claim_ids: tuple[str, ...] = ()
    assumption_ids: tuple[str, ...] = ()
    due_at: DueAt = DueAt.DURING_MONTH
    once: bool = False
    cause: Cause | None = None

    @property
    def known(self) -> bool:
        return self.lo == self.hi and self.status not in UNRESOLVED


@dataclass(frozen=True, slots=True)
class Total:
    lo: Money
    hi: Money | None
    open: tuple[Line, ...]

    @property
    def known(self) -> bool:
        return not self.open


@dataclass(frozen=True, slots=True)
class Month:
    days: int
    lines: tuple[Line, ...]
    expense: Total
    cash: Total


@dataclass(frozen=True, slots=True)
class Ledger:
    ordinary: tuple[Line, ...]
    signing: tuple[Line, ...]
    one_time: tuple[Line, ...]  # full amounts, whether refundable or not
    months: tuple[Month, ...]
    recurring: Total
    due_at_signing: Total
    horizon: Total
    refundable: Total
    beyond: Total
    first_rent: Total  # rent of the first billing interval


def rounded(amount: Money) -> int:
    """Half up."""
    return amount if isinstance(amount, int) else floor(amount + Fraction(1, 2))


def total(lines: Iterable[Line]) -> Total:
    lo: Money = 0
    hi: Money | None = 0
    unresolved = []
    for line in lines:
        lo += line.lo
        hi = None if hi is None or line.hi is None else hi + line.hi
        if not line.known:
            unresolved.append(line)
    return Total(lo, hi, tuple(unresolved))


def _open_status(*statuses: EvidenceStatus) -> EvidenceStatus:
    return EvidenceStatus.CONFLICTING if EvidenceStatus.CONFLICTING in statuses else EvidenceStatus.UNKNOWN


def _cost_line(cost: Cost, lo: Money, hi: Money | None, formula: str, **extra: object) -> Line:
    fields: dict[str, object] = dict(
        item=cost.item, category=cost.category.value, charge_id=cost.charge_id, lo=lo, hi=hi, status=cost.status,
        formula=formula, claim_ids=cost.claim_ids, assumption_ids=cost.assumption_ids, due_at=cost.due_at,
        once=cost.cadence == Cadence.ONE_TIME)
    return Line(**(fields | extra))  # type: ignore[arg-type]


def _open_rent(cause: Cause | None, status: EvidenceStatus) -> Line:
    return Line(ChargeCategory.RENT.value, ChargeCategory.RENT.value, None, 0, None, _open_status(status),
                'rent not determined', due_at=DueAt.SIGNING, cause=cause)


def _formula(cost: Cost, text: str) -> str:
    if cost.treatment == Treatment.INCLUDED:
        return f'included in {cost.included_in}'
    if cost.treatment == Treatment.CAPPED:
        return f'{text}, excess over the included limit'
    if cost.treatment in (Treatment.FREE, Treatment.NOT_APPLICABLE):
        return cost.treatment.value.replace('_', ' ')
    return text


class _Builder:
    def __init__(self, resolved: Resolved):
        self.resolved = resolved
        self.interval: int | None = resolved.interval.value
        costs = resolved.costs.values()
        self.rents = [c for c in costs if c.category == ChargeCategory.RENT]
        # An ineligible renter pays ordinary rent, so the promotion does not exist for them.
        self.promos = [c for c in costs if c.category == ChargeCategory.PROMO_RENT
                       and c.eligibility != PromoEligibility.INELIGIBLE]
        self.recurring = [c for c in costs if c.cadence in (Cadence.MONTHLY, Cadence.PER_OFFICE_DAY)
                          and c.category not in (ChargeCategory.RENT, ChargeCategory.PROMO_RENT)]
        self.one_time = [c for c in costs if c.cadence == Cadence.ONE_TIME]

    # --- Rent

    def _monthly_rent(self, cost: Cost) -> Line:
        name = 'promotional rent' if cost.category == ChargeCategory.PROMO_RENT else 'monthly rent'
        if cost.cadence == Cadence.MONTHLY:
            return _cost_line(cost, cost.lo, cost.hi, _formula(cost, name))
        interval = self.resolved.interval
        if self.interval is None:
            # One interval is at least a month, so a month costs at most the whole amount.
            return _cost_line(cost, 0, cost.hi, f'{name}, billing interval unknown', cause=Cause.INTERVAL,
                              status=_open_status(cost.status, interval.status))
        return _cost_line(
            cost, Fraction(cost.lo, self.interval), None if cost.hi is None else Fraction(cost.hi, self.interval),
            _formula(cost, f'{name}, one {self.interval}-month payment / {self.interval}'),
            claim_ids=cost.claim_ids + interval.claim_ids,
            assumption_ids=cost.assumption_ids + interval.assumption_ids)

    def ordinary_rent(self, month: int) -> Line:
        cost = next((c for c in self.rents if c.covers(month)), None)
        return self._monthly_rent(cost) if cost else _open_rent(None, EvidenceStatus.UNKNOWN)

    @staticmethod
    def _promo_certain(promo: Cost, month: int) -> bool:
        """Without an end month, only the first month is sure."""
        return (promo.eligibility == PromoEligibility.CONFIRMED and promo.covers(month)
                and (promo.to_month is not None or month == promo.from_month))

    def rent(self, month: int) -> Line:
        promo = next((c for c in self.promos if c.covers(month)), None)
        if promo is None:
            return self.ordinary_rent(month)
        reduced = self._monthly_rent(promo)
        if self._promo_certain(promo, month):
            return reduced
        ordinary = self.ordinary_rent(month)
        if reduced.known and ordinary.known and reduced.lo == ordinary.lo:
            return ordinary
        eligible = promo.eligibility == PromoEligibility.CONFIRMED
        return replace(
            reduced, lo=min(reduced.lo, ordinary.lo),
            hi=None if reduced.hi is None or ordinary.hi is None else max(reduced.hi, ordinary.hi),
            status=_open_status(reduced.status, ordinary.status), formula='promotional or ordinary rent',
            claim_ids=reduced.claim_ids + ordinary.claim_ids,
            assumption_ids=reduced.assumption_ids + ordinary.assumption_ids,
            due_at=reduced.due_at if reduced.due_at == ordinary.due_at else DueAt.UNKNOWN,
            cause=Cause.PROMO_LENGTH if eligible else Cause.PROMO_ELIGIBILITY)

    def rent_between(self, first: int, last: int) -> Iterator[Line]:
        """Rent for whole months, one line per stretch of equal rent. Long contracts stay cheap."""
        if last < first:
            return
        cuts = {first, last + 1}
        for cost in chain(self.rents, self.promos):
            cuts.add(cost.from_month)
            cuts.add(cost.from_month + 1)  # the end of the only sure month of an open promotion
            if cost.to_month is not None:
                cuts.add(cost.to_month + 1)
        previous: Line | None = None
        count = 0
        for start, end in pairwise(sorted(c for c in cuts if first <= c <= last + 1)):
            line = self.rent(start)
            if previous is not None and line != previous:
                yield self._times(previous, count)
                count = 0
            previous = line
            count += end - start
        assert previous is not None
        yield self._times(previous, count)

    @staticmethod
    def _times(line: Line, count: int) -> Line:
        if count == 1:
            return line
        return replace(line, lo=line.lo * count, hi=None if line.hi is None else line.hi * count,
                       formula=f'{count} months x ({line.formula})')

    def first_payment(self) -> tuple[Line, ...]:
        if self.interval is not None:
            assumed = self.resolved.interval.assumption_ids
            lines = self.rent_between(1, self.interval)
            return tuple(replace(line, assumption_ids=tuple(dict.fromkeys(line.assumption_ids + assumed)))
                         for line in lines) if assumed else tuple(lines)
        line = self.rent(1)
        cost = self.resolved.costs.get(line.item)
        if cost and cost.cadence == Cadence.PER_INTERVAL and cost.to_month is None and not self.promos:
            return (_cost_line(cost, cost.lo, cost.hi, 'one whole billing interval'),)
        return (replace(line, hi=None, status=_open_status(line.status, self.resolved.interval.status),
                        formula='first billing interval, length unknown', cause=line.cause or Cause.INTERVAL),)

    def later_payment(self, month: int) -> tuple[Line, ...]:
        """Rent paid in a month after the first. A whole interval is paid in its first month."""
        if self.interval is None:
            return (_open_rent(Cause.INTERVAL, self.resolved.interval.status),)
        if (month - 1) % self.interval:
            return ()
        return tuple(self.rent_between(month, month + self.interval - 1))

    def beyond(self, stay: int) -> Total:
        """Rent after the stay that is prepaid or committed. Intervals are paid whole."""
        commitment, interval = self.resolved.commitment, self.interval
        last = max(stay, commitment.value or 1)
        lines = []
        if interval is None:
            lines.append(_open_rent(Cause.INTERVAL, self.resolved.interval.status))
        else:
            last = -(-last // interval) * interval
        if commitment.value is None and commitment.status != EvidenceStatus.NOT_APPLICABLE:
            lines.append(_open_rent(Cause.COMMITMENT, commitment.status))
        return total(chain(self.rent_between(stay + 1, last), lines))

    # --- Other charges

    def _inclusion_applies(self, cost: Cost, month: int, promotions: bool) -> bool:
        """A charge included in a price that is not paid this month is not included this month."""
        if cost.included_in is None:
            return True
        parent = self.resolved.costs.get(cost.included_in)
        if parent is None or parent.cadence == Cadence.ONE_TIME:
            return True
        if parent.category == ChargeCategory.PROMO_RENT:
            return promotions and self._promo_certain(parent, month)
        return parent.covers(month)

    def charge(self, cost: Cost, month: int, days: int, promotions: bool = True) -> Line:
        if cost.cadence == Cadence.PER_OFFICE_DAY and days == 0:
            return _cost_line(cost, 0, 0, 'no office days', status=EvidenceStatus.NOT_APPLICABLE)
        if not self._inclusion_applies(cost, month, promotions):
            return _cost_line(cost, 0, None, f'{cost.included_in} does not apply this month',
                              status=_open_status(cost.status))
        if cost.cadence == Cadence.PER_OFFICE_DAY:
            amount = cost.lo if cost.known else 'unknown'
            return _cost_line(cost, cost.lo * days, None if cost.hi is None else cost.hi * days,
                              _formula(cost, f'{days} days x {amount} per office day'))
        if cost.cadence == Cadence.MONTHLY:
            return _cost_line(cost, cost.lo, cost.hi, _formula(cost, 'monthly charge'))
        kind = {Refundability.REFUNDABLE: 'refundable', Refundability.UNKNOWN: 'refundability unknown,'}
        name = 'deposit' if cost.category == ChargeCategory.DEPOSIT else 'one-time charge'
        return _cost_line(cost, cost.lo, cost.hi,
                          _formula(cost, f'{kind.get(cost.refundable, "nonrefundable")} {name}'))

    def charges(self, month: int, days: int, promotions: bool = True) -> list[Line]:
        return [self.charge(c, month, days, promotions) for c in self.recurring if c.covers(month)]

    def travel(self, days: int) -> Line:
        journey = self.resolved.journey
        travel_pass = journey.travel_pass if journey else None
        if days == 0 and not (travel_pass and travel_pass.payable_at_zero_days):
            return Line(TRAVEL, TRAVEL, None, 0, 0, EvidenceStatus.NOT_APPLICABLE, 'no office days')
        if journey is None:
            return Line(TRAVEL, TRAVEL, None, 0, None, EvidenceStatus.UNKNOWN, 'no route for this destination and mode')
        lo = days * sum(cost or 0 for cost in journey.trip_costs)
        complete = days == 0 or None not in journey.trip_costs
        parts = []
        if journey.trip_costs:
            per_trip = 'unknown' if journey.roundtrip_cost is None else journey.roundtrip_cost
            parts.append(f'{days} days x {per_trip} per round trip')
        if travel_pass:
            lo += travel_pass.monthly_idr or 0
            complete = complete and travel_pass.monthly_idr is not None
            parts.append(f'monthly pass {"unknown" if travel_pass.monthly_idr is None else travel_pass.monthly_idr}')
        known = EvidenceStatus.USER_ASSUMED if journey.cost_assumption_ids else EvidenceStatus.OBSERVED
        return Line(TRAVEL, TRAVEL, None, lo, lo if complete else None,
                    known if complete else EvidenceStatus.UNKNOWN, ' + '.join(parts),
                    journey.cost_claim_ids, journey.cost_assumption_ids)


def _at_most(line: Line, cause: Cause) -> Line:
    """The line may count in full or not at all."""
    if line.lo == line.hi == 0 and line.known:
        return line
    return replace(line, lo=0, status=_open_status(line.status), cause=cause if line.known else line.cause)


def _split(line: Line, signing: list[Line], cash: list[Line]) -> None:
    if line.due_at == DueAt.SIGNING:
        signing.append(line)
    elif line.due_at == DueAt.DURING_MONTH:
        cash.append(line)
    else:
        line = _at_most(line, Cause.DUE_DATE)
        signing.append(line)
        cash.append(line)


def build_ledger(resolved: Resolved, stay: int, ordinary_days: int, schedule: Sequence[int]) -> Ledger:
    """``schedule`` has one attendance count for each month of the stay.

    A nonrefundable one-time charge is part of the expense of the month it falls in, month 1
    when it is due at signing, so the monthly expenses add up to the total for the stay.
    """
    book = _Builder(resolved)
    signing: list[Line] = []
    cash: list[list[Line]] = [[] for _ in range(stay)]
    expense: list[list[Line]] = [[] for _ in range(stay)]
    one_time: list[Line] = []
    refundable: list[Line] = []

    first_rent = book.first_payment()
    for line in first_rent:
        _split(line, signing, cash[0])
    for index, days in enumerate(schedule):
        month = index + 1
        expense[index].append(book.rent(month))
        if index:
            cash[index] += book.later_payment(month)
        lines = book.charges(month, days)
        travel = book.travel(days)
        expense[index] += lines
        expense[index].append(travel)
        cash[index].append(travel)
        if index:
            cash[index] += lines
        else:
            for line in lines:
                _split(line, signing, cash[0])

    for cost in book.one_time:
        month = cost.from_month if cost.due_at == DueAt.DURING_MONTH else 1
        if month > stay:
            continue
        line = book.charge(cost, month, 0)
        one_time.append(line)
        _split(line, signing, cash[month - 1])
        if cost.refundable == Refundability.REFUNDABLE:
            refundable.append(line)
        elif cost.refundable == Refundability.UNKNOWN:
            maybe = _at_most(line, Cause.REFUNDABILITY)
            refundable.append(maybe)
            expense[month - 1].append(maybe)
        else:
            expense[month - 1].append(line)

    ordinary = (book.ordinary_rent(stay), *book.charges(stay, ordinary_days, promotions=False),
                book.travel(ordinary_days))
    return Ledger(
        ordinary=ordinary, signing=tuple(signing), one_time=tuple(one_time),
        months=tuple(Month(days, tuple(lines), total(lines), total(paid))
                     for days, lines, paid in zip(schedule, expense, cash)),
        recurring=total(ordinary), due_at_signing=total(signing), horizon=total(chain.from_iterable(expense)),
        refundable=total(refundable), beyond=book.beyond(stay), first_rent=total(first_rent))
