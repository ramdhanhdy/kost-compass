"""Metric arithmetic: exact counts, honest denominators, seeded group bootstrap."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
import math
import random
from typing import TypeVar

from ..contracts import Metric

T = TypeVar('T')

NO_ANSWER = 'no_answer'
# Below this many independent groups the report warns that intervals are fragile.
FEW_GROUPS = 20


def decimal(value: Fraction | int, places: int = 4) -> Decimal:
    value = Fraction(value)
    return (Decimal(value.numerator) / Decimal(value.denominator)).quantize(
        Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


@dataclass(frozen=True, slots=True)
class Bootstrap:
    """Percentile intervals over whole groups. Each metric has its own random stream,
    so adding a metric never changes the interval of another."""

    seed: int
    resamples: int

    def interval(self, name: str, groups: Sequence[T],
                 statistic: Callable[[Sequence[T]], Fraction | None]) -> tuple[Fraction, Fraction] | None:
        """95% interval, or None with fewer than two groups or when over 5% of
        resamples leave the statistic undefined."""
        if len(groups) < 2:
            return None
        rng = random.Random(f'{self.seed}:{name}')
        values = []
        for _ in range(self.resamples):
            value = statistic(rng.choices(groups, k=len(groups)))
            if value is not None:
                values.append(value)
        if len(values) * 20 < self.resamples * 19:
            return None
        values.sort(key=float)  # comparing Fractions directly is several times slower
        last = len(values) - 1
        return values[math.floor(last * 0.025)], values[math.ceil(last * 0.975)]


def unavailable(name: str, reason: str, unit: str = 'share', *, numerator: int | None = None,
                denominator: int | None = None, groups: int | None = None) -> Metric:
    return Metric(name=name, value=None, unit=unit, numerator=numerator, denominator=denominator,
                  groups=groups, unavailable_reason=reason)


def measured(name: str, value: Fraction | int, unit: str, *, numerator: int | None = None,
             denominator: int | None = None, groups: int | None = None,
             interval: tuple[Fraction, Fraction] | None = None, places: int = 4) -> Metric:
    low, high = interval or (None, None)
    return Metric(name=name, value=decimal(value, places), unit=unit, numerator=numerator,
                  denominator=denominator, groups=groups,
                  ci_low=None if low is None else decimal(low, places),
                  ci_high=None if high is None else decimal(high, places))


def pooled(parts: Iterable[tuple[int, int]]) -> Fraction | None:
    top = bottom = 0
    for numerator, denominator in parts:
        top += numerator
        bottom += denominator
    return Fraction(top, bottom) if bottom else None


def share(name: str, by_group: Mapping[Hashable, tuple[int, int]], bootstrap: Bootstrap,
          reason: str) -> Metric:
    """A proportion pooled over groups. Groups without any scored record are left out."""
    parts = [by_group[key] for key in sorted(by_group, key=str) if by_group[key][1]]
    value = pooled(parts)
    if value is None:
        return unavailable(name, reason, numerator=0, denominator=0)
    return measured(name, value, 'share', numerator=sum(p[0] for p in parts),
                    denominator=sum(p[1] for p in parts), groups=len(parts),
                    interval=bootstrap.interval(name, parts, pooled))


def tally(records: Iterable[tuple[Hashable, bool]]) -> dict[Hashable, tuple[int, int]]:
    """(group, hit) records to hits and totals per group."""
    result: dict[Hashable, tuple[int, int]] = {}
    for group, hit in records:
        hits, total = result.get(group, (0, 0))
        result[group] = hits + bool(hit), total + 1
    return result


# --- Classification -------------------------------------------------------

Confusion = Counter[tuple[str, str]]
"""Counts by (expected label, answer). The answer can be ``no_answer``."""


def class_scores(confusion: Confusion, label: str) -> tuple[int, int, int]:
    """True positives, false positives, false negatives."""
    hit = confusion[label, label]
    return (hit, sum(n for (gold, said), n in confusion.items() if said == label and gold != label),
            sum(n for (gold, said), n in confusion.items() if gold == label and said != label))


def macro_f1(parts: Sequence[Confusion]) -> Fraction | None:
    """Unweighted mean F1 over the labels that occur in the expected answers."""
    confusion = Confusion()
    for part in parts:
        confusion.update(part)
    labels = {gold for (gold, _), count in confusion.items() if count}
    if not labels:
        return None
    total = Fraction(0)
    for label in labels:
        hit, wrong, missed = class_scores(confusion, label)
        total += Fraction(2 * hit, 2 * hit + wrong + missed)
    return total / len(labels)


# --- Paired comparison ----------------------------------------------------

def paired_difference(parts: Sequence[tuple[int, int, int]]) -> Fraction | None:
    """(left hits, right hits, records) per group to the difference in shares."""
    records = sum(p[2] for p in parts)
    return Fraction(sum(p[0] - p[1] for p in parts), records) if records else None


def mcnemar_exact(only_left: int, only_right: int) -> Fraction | None:
    """Two-sided exact p-value on the discordant pairs. None without a discordant pair."""
    discordant = only_left + only_right
    if not discordant:
        return None
    tail = sum(math.comb(discordant, k) for k in range(min(only_left, only_right) + 1))
    return min(Fraction(1), Fraction(2 * tail, 2 ** discordant))


def percentile(values: Sequence[int], percent: int) -> int:
    """Nearest rank. ``values`` must not be empty."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(len(ordered) * percent / 100) - 1)]
