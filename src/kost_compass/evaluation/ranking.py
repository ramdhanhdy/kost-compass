"""Compare rankings of one fixed candidate set, and test them against verified facts.

A changed order is reported as a change. Only verified facts can show that it is better.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from itertools import combinations

from ..contracts import (
    Assessment, AssessmentStatus, Assumption, Cadence, ChargeCategory, ComparisonResult, DataKind,
    GateName, GateOutcome, Objective, OfferBundle, ReasonCode, Scenario, Treatment, canonical_json,
)
from ..geo import haversine_km
from ..ranking import assess_listing
from .metrics import Bootstrap, measured, share, unavailable
from .records import Protocol, VerifiedOffer, problem
from .splits import SplitIndex
from .tables import Table

PRODUCT = 'commute_aware'
LEGACY = 'legacy_rank'
TRAVEL = 'travel'
Facts = Mapping[tuple[str, str], VerifiedOffer]


@dataclass(frozen=True, slots=True)
class Ranking:
    """``ordered`` is the full order a method gives; ``fitting`` is the part it presents as
    within budget. A method without a cost figure presents everything it can order."""

    ordered: tuple[str, ...]
    fitting: tuple[str, ...]


def _assessments(result: ComparisonResult) -> dict[str, Assessment]:
    return {item.offer_id: item
            for item in (*result.eligible, *result.unranked, *result.review, *result.excluded)}


def _ids(items: Sequence[Assessment]) -> tuple[str, ...]:
    return tuple(item.offer_id for item in items)


# --- Baselines ------------------------------------------------------------

def published_rent(bundle: OfferBundle) -> int | None:
    """The ordinary monthly rent as advertised. A yearly or missing price stays unknown."""
    rents = [c for c in bundle.offer.charges if c.category == ChargeCategory.RENT
             and c.treatment == Treatment.PAYABLE and c.cadence == Cadence.MONTHLY]
    return max(rents, key=lambda c: c.from_month).amount_idr if rents else None


def _listing(bundle: OfferBundle) -> dict:
    """The row the original ``rank`` command would read for this offer."""
    rent, place = published_rent(bundle), bundle.location
    return {'offer_id': bundle.offer_id, 'price_idr': rent,
            'price_period': 'unknown' if rent is None else 'month',
            'latitude': place.lat if place else None, 'longitude': place.lon if place else None,
            'coordinate_precision': place.precision.value if place else 'unknown'}


def _legacy(offers: Sequence[OfferBundle], target: tuple[float, float], budget: int) -> Ranking:
    rows = [assess_listing(_listing(bundle), target, budget) for bundle in offers]
    # The same key as the rank command in cli.py; a test compares the two.
    priority = {'within_budget': 0, 'unknown': 1, 'over_budget': 2}
    rows.sort(key=lambda row: (priority[row['budget_status']],
                               row['distance_km'] if row['distance_km'] is not None else float('inf')))
    return Ranking(tuple(row['offer_id'] for row in rows),
                   tuple(row['offer_id'] for row in rows if row['budget_status'] == 'within_budget'))


def _by_amount(amounts: Mapping[str, int | None], budget: int | None) -> Ranking:
    known = sorted((amount, offer_id) for offer_id, amount in amounts.items() if amount is not None)
    return Ranking(tuple(offer_id for _, offer_id in known),
                   tuple(offer_id for amount, offer_id in known if budget is None or amount <= budget))


def _housing_cost(item: Assessment) -> int | None:
    """Ordinary month without travel, or None while any part of it is unknown."""
    amounts = [line.amount_idr for line in item.ordinary_lines if line.category != TRAVEL]
    unknown = any(cost.category != TRAVEL and cost.cadence != Cadence.ONE_TIME for cost in item.unknown_costs)
    return None if unknown or None in amounts else sum(amounts)


def rank_all(offers: Sequence[OfferBundle], scenario: Scenario,
             result: ComparisonResult) -> dict[str, Ranking]:
    """Every method on the same candidates. A method without its inputs is left out."""
    rankings = {'cheapest_rent': _by_amount({b.offer_id: published_rent(b) for b in offers},
                                            scenario.recurring_budget_idr)}
    place = scenario.destination.location
    if place is not None and place.lat is not None:
        target = place.lat, place.lon
        near = sorted((haversine_km(*target, b.location.lat, b.location.lon), b.offer_id) for b in offers
                      if b.location and b.location.lat is not None
                      and b.location.precision in ('property', 'address'))
        order = tuple(offer_id for _, offer_id in near)
        rankings['nearest'] = Ranking(order, order)
        if scenario.recurring_budget_idr is not None:
            rankings[LEGACY] = _legacy(offers, target, scenario.recurring_budget_idr)
    rankings['all_in_cost'] = _by_amount({key: _housing_cost(item) for key, item in _assessments(result).items()},
                                         scenario.recurring_budget_idr)
    eligible = _ids(result.eligible)
    rankings[PRODUCT] = Ranking(eligible, eligible)
    rankings['pareto'] = Ranking(result.pareto_offer_ids, result.pareto_offer_ids)
    return rankings


# --- Verified facts -------------------------------------------------------

def violations(fact: VerifiedOffer, scenario: Scenario) -> tuple[list[str], bool]:
    """Limits the verified facts break, and whether every active limit could be checked."""
    checks: list[tuple[str, int | None, int | None]] = [
        ('recurring_budget', fact.recurring_idr, scenario.recurring_budget_idr),
        ('move_in_cash', fact.move_in_idr, scenario.move_in_limit_idr),
        ('commute_time', fact.roundtrip_minutes if any(scenario.schedule) else 0, scenario.max_roundtrip_minutes),
        ('commitment', fact.commitment_months, scenario.max_commitment_months or scenario.stay_months)]
    broken = [name for name, value, limit in checks if limit is not None and value is not None and value > limit]
    complete = all(value is not None for _, value, limit in checks if limit is not None)
    if scenario.must_have:
        if fact.must_haves_met is None:
            complete = False
        elif not fact.must_haves_met:
            broken.append('must_have')
    return broken, complete


def feasible(fact: VerifiedOffer | None, scenario: Scenario) -> bool | None:
    if fact is None:
        return None
    broken, complete = violations(fact, scenario)
    return False if broken else True if complete else None


@dataclass(frozen=True, slots=True)
class Regret:
    outcome: str  # scored, no_answer, infeasible_selection, unverified, set_not_choice
    selected_idr: int | None = None
    best_idr: int | None = None

    @property
    def amount(self) -> int | None:
        return self.selected_idr - self.best_idr if self.outcome == 'scored' else None


def regret(top: str | None, offer_ids: Sequence[str], scenario: Scenario, facts: Facts) -> Regret:
    """Verified cost of the choice above the cheapest feasible one. It needs every candidate verified."""
    states = {key: feasible(facts.get((scenario.scenario_id, key)), scenario) for key in offer_ids}
    if top is None:
        return Regret('no_answer')
    if states[top] is False:
        return Regret('infeasible_selection')
    costs = {key: facts[scenario.scenario_id, key].recurring_idr for key, state in states.items() if state}
    if None in states.values() or None in costs.values():
        return Regret('unverified')
    return Regret('scored', costs[top], min(costs.values()))


# --- Ablation -------------------------------------------------------------

STAGES = ('rent_only', 'plus_fees', 'plus_travel', 'plus_contract_conditions', 'plus_missing_evidence')


def ablation(result: ComparisonResult, scenario: Scenario) -> dict[str, Ranking]:
    """One rule added per stage over a fixed candidate set.

    The first four stages order offers by the amounts that are known. An unknown amount is
    not estimated: it is simply absent from the sum, which is the error the last stage removes
    by sending such offers to review.
    """
    items = _assessments(result)
    budget = scenario.recurring_budget_idr

    def known(item: Assessment, keep) -> int | None:
        rent = [line for line in item.ordinary_lines if line.category == ChargeCategory.RENT]
        if not rent or any(line.amount_idr is None for line in rent):
            return None
        return sum(line.amount_idr for line in item.ordinary_lines
                   if line.amount_idr is not None and keep(line.category))

    def allowed(item: Assessment) -> bool:
        broken = any(gate.outcome == GateOutcome.FAIL and gate.gate != GateName.RECURRING_BUDGET
                     for gate in item.gates)
        return not broken and all(r.code != ReasonCode.COMMITMENT_BEYOND_STAY for r in item.reasons)

    rent = {key: known(item, lambda category: category == ChargeCategory.RENT) for key, item in items.items()}
    fees = {key: known(item, lambda category: category != TRAVEL) for key, item in items.items()}
    travel = {key: known(item, lambda category: True) for key, item in items.items()}
    contract = {key: amount for key, amount in travel.items() if allowed(items[key])}
    stages = [_by_amount(amounts, budget) for amounts in (rent, fees, travel, contract)]
    # Shown lists hold only what fits the budget, as the full tool does.
    stages = [Ranking(stage.fitting, stage.fitting) for stage in stages]
    eligible = _ids(result.eligible)
    return dict(zip(STAGES, [*stages, Ranking(eligible, eligible)]))


def reversals(left: Sequence[str], right: Sequence[str]) -> int:
    """Pairs that both orders contain, in opposite order."""
    place = {key: i for i, key in enumerate(right)}
    common = [key for key in left if key in place]
    return sum(place[a] > place[b] for a, b in combinations(common, 2))


# --- Report ---------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class Judged:
    """Verified outcome of every offer a method presents as fitting, not only its first few:
    the claim that an offer fits is made for all of them."""

    recommended: tuple[str, ...]
    cost_verified: int
    over_budget: int
    fully_checked: int
    breaking_any: int


def judge(ranking: Ranking, scenario: Scenario, facts: Facts) -> Judged:
    recommended = ranking.fitting
    known = [fact for key in recommended if (fact := facts.get((scenario.scenario_id, key)))]
    priced = [fact for fact in known if fact.recurring_idr is not None]
    limit = scenario.recurring_budget_idr
    states = [feasible(fact, scenario) for fact in known]
    return Judged(recommended, 0 if limit is None else len(priced),
                  0 if limit is None else sum(fact.recurring_idr > limit for fact in priced),
                  sum(state is not None for state in states), sum(state is False for state in states))


def score_decisions(offers: Sequence[OfferBundle], scenarios: Sequence[Scenario], verified: Sequence[VerifiedOffer],
                    index: SplitIndex | None, protocol: Protocol, bootstrap: Bootstrap,
                    metrics: list) -> list[Table]:
    # Imported here because evidence-only manifests do not need the decision core.
    from ..decision import compare_offers

    by_id = {bundle.offer_id: bundle for bundle in offers}
    offer_ids = tuple(sorted(by_id))
    scenario_ids = [scenario.scenario_id for scenario in scenarios]
    if len(set(scenario_ids)) != len(scenario_ids):
        raise problem('scenario', 'duplicate_id', 'two scenarios have the same scenario_id')
    facts: dict[tuple[str, str], VerifiedOffer] = {}
    for fact in verified:
        key = fact.scenario_id, fact.offer_id
        if key in facts:
            raise problem('verified', 'duplicate_id', f'{" ".join(key)} is verified twice')
        if fact.scenario_id not in scenario_ids:
            raise problem('verified', 'unknown_reference', f'{fact.scenario_id} is not a scenario of this run')
        facts[key] = fact

    def group(offer_id: str) -> str:
        if index is not None:
            return index.group(offer_id)
        place = by_id[offer_id].property
        return place.property_id if place else offer_id

    top_k = protocol.top_k
    rankings = Table('rankings', (
        'scenario', 'method', 'variant', 'candidates', 'ordered', 'recommended', 'eligible', 'unranked', 'review',
        'excluded', 'order', 'top', 'top_differs_from_legacy', f'top_{top_k}_shared_with_legacy',
        'reversals_against_legacy', 'cost_verified', 'cost_unverified', 'over_budget', 'false_affordability',
        'fully_checked', 'breaking_any_limit', 'regret_outcome', 'regret_idr'))
    steps = Table('ablation', (
        'scenario', 'stage', 'shown', 'shown_with_unknown_cost', 'order', 'top', 'top_changed', 'reversals',
        'removed', 'top_changed_from_first', 'reversals_from_first', 'removed_from_first', 'cost_verified',
        'over_budget', 'review'))
    spread: dict[str, dict[str, tuple[int, int]]] = {}
    unverified: dict[str, int] = {}
    regrets: dict[str, list[Regret]] = {}
    changed: list[bool] = []
    decided = correct = undecided = 0
    ledger_offers = ledger_equal = passed = passed_wrong = 0

    for scenario in scenarios:
        result = compare_offers([by_id[key] for key in offer_ids], scenario)
        items = _assessments(result)
        eligible = set(_ids(result.eligible))
        methods = rank_all([by_id[key] for key in offer_ids], scenario, result)
        legacy = methods.get(LEGACY)
        rows = [(name, 'as_published' if name not in (PRODUCT, 'pareto') else 'full', ranking)
                for name, ranking in methods.items()]
        rows += [(name, 'same_constraints', Ranking(*(tuple(key for key in part if key in eligible)
                                                     for part in (ranking.ordered, ranking.fitting))))
                 for name, ranking in methods.items() if name not in (PRODUCT, 'pareto')]
        for name, variant, ranking in rows:
            judged = judge(ranking, scenario, facts)
            top = judged.recommended[0] if judged.recommended else None
            # The Pareto offers are alternatives to choose from, not a choice.
            outcome = Regret('set_not_choice') if name == 'pareto' else regret(top, offer_ids, scenario, facts)
            legacy_top = legacy.fitting[0] if legacy and legacy.fitting else None
            rankings.add(
                scenario.scenario_id, name, variant, len(offer_ids), len(ranking.ordered), len(judged.recommended),
                len(result.eligible), len(result.unranked), len(result.review), len(result.excluded),
                ranking.ordered, top or 'none', None if legacy is None else top != legacy_top,
                None if legacy is None else len(set(ranking.fitting[:top_k]) & set(legacy.fitting[:top_k])),
                None if legacy is None else reversals(ranking.ordered, legacy.ordered), judged.cost_verified,
                len(judged.recommended) - judged.cost_verified, judged.over_budget,
                Fraction(judged.over_budget, judged.cost_verified) if judged.cost_verified else None,
                judged.fully_checked, judged.breaking_any, outcome.outcome, outcome.amount)
            if variant == 'same_constraints':
                continue
            regrets.setdefault(name, []).append(outcome)
            unverified[name] = unverified.get(name, 0) + len(judged.recommended) - judged.cost_verified
            by_group = spread.setdefault(name, {})
            for key in judged.recommended:
                fact = facts.get((scenario.scenario_id, key))
                if fact and fact.recurring_idr is not None and scenario.recurring_budget_idr is not None:
                    over, total = by_group.get(group(key), (0, 0))
                    by_group[group(key)] = over + (fact.recurring_idr > scenario.recurring_budget_idr), total + 1
            if name == PRODUCT and legacy is not None:
                changed.append(top != legacy_top)

        stages = ablation(result, scenario)
        first = previous = stages[STAGES[0]]
        for stage, ranking in stages.items():
            judged = judge(ranking, scenario, facts)
            top = ranking.ordered[:1]
            steps.add(scenario.scenario_id, stage, len(ranking.ordered),
                      sum(items[key].recurring_idr is None for key in ranking.ordered), ranking.ordered,
                      top[0] if top else 'none', top != previous.ordered[:1],
                      reversals(previous.ordered, ranking.ordered),
                      len(set(previous.ordered) - set(ranking.ordered)), top != first.ordered[:1],
                      reversals(first.ordered, ranking.ordered), len(set(first.ordered) - set(ranking.ordered)),
                      judged.cost_verified, judged.over_budget,
                      len(result.review) if stage == STAGES[-1] else 0)
            previous = ranking

        for key, item in items.items():
            fact = facts.get((scenario.scenario_id, key))
            truth = feasible(fact, scenario)
            if truth is not None:
                if item.status == AssessmentStatus.REVIEW:
                    undecided += 1
                else:
                    decided += 1
                    correct += (item.status == AssessmentStatus.ELIGIBLE) == truth
            complete = None not in (item.recurring_idr, item.due_at_signing_idr, item.commute.roundtrip_minutes)
            if (fact and complete and not item.assumption_ids and scenario.data_kind == DataKind.SYNTHETIC
                    and None not in (fact.recurring_idr, fact.move_in_idr)):
                ledger_offers += 1
                ledger_equal += (item.recurring_idr, item.due_at_signing_idr) == (fact.recurring_idr,
                                                                                fact.move_in_idr)
                if item.status == AssessmentStatus.ELIGIBLE and truth is not None:
                    passed += 1
                    passed_wrong += not truth

    # The plain name is the product. The other methods carry their own.
    for name in spread:
        suffix = '' if name == PRODUCT else f'.{name}'
        metrics.append(share(f'false_affordability{suffix}', spread[name], bootstrap,
                             'No independently verified costs'))
        metrics.append(measured(f'unverified_recommendations{suffix}', unverified[name], 'offers', places=0,
                                numerator=unverified[name]))
        if name == 'pareto':
            continue
        outcomes = regrets[name]
        amounts = [item.amount for item in outcomes if item.outcome == 'scored']
        if amounts:
            metrics.append(measured(f'mean_regret{suffix}', Fraction(sum(amounts), len(amounts)), 'idr_per_month',
                                    numerator=sum(amounts), denominator=len(amounts), places=0))
        else:
            metrics.append(unavailable(f'mean_regret{suffix}', 'No scenario has a feasible choice and verified '
                                       'facts for every candidate', 'idr_per_month', denominator=0))
        metrics.append(measured(f'infeasible_choices{suffix}',
                                sum(item.outcome == 'infeasible_selection' for item in outcomes), 'scenarios',
                                numerator=sum(item.outcome == 'infeasible_selection' for item in outcomes),
                                denominator=len(outcomes), places=0))
        metrics.append(measured(f'no_answer{suffix}', sum(item.outcome == 'no_answer' for item in outcomes),
                                'scenarios', numerator=sum(item.outcome == 'no_answer' for item in outcomes),
                                denominator=len(outcomes), places=0))
    # Scenarios share the same properties, so these counts get no interval.
    metrics.append(_counted('top_choice_changed', sum(changed), len(changed),
                            'The original ranking needs a destination point and a budget'))
    metrics.append(_counted('eligibility_correct', correct, decided, 'No decided offer has complete verified facts'))
    metrics.append(_counted('eligibility_review', undecided, undecided + decided,
                            'No offer has complete verified facts'))
    oracle = 'No complete synthetic ledger with an independent oracle'
    metrics.append(_counted('oracle_ledger_equal', ledger_equal, ledger_offers, oracle))
    metrics.append(_counted('oracle_constraint_violations', passed_wrong, passed, oracle))
    return [rankings, steps, *_sensitivity([by_id[key] for key in offer_ids], scenarios, protocol)]


def _counted(name: str, top: int, bottom: int, reason: str):
    if not bottom:
        return unavailable(name, reason, numerator=0, denominator=0)
    return measured(name, Fraction(top, bottom), 'share', numerator=top, denominator=bottom)


# --- Sensitivity ----------------------------------------------------------

def _assumption_sets(scenario: Scenario) -> list[tuple[str, tuple[Assumption, ...]]]:
    """The stated case, then each uncertain input at its low and high end, one at a time."""
    sets: list[tuple[str, tuple[Assumption, ...]]] = [('as_stated', ())]
    for i, item in enumerate(scenario.uncertainty):
        for end, value in (('low', item.low), ('high', item.high)):
            name = ' '.join(part for part in (item.offer_id or 'all', item.key or item.field.value, end) if part)
            sets.append((name, (Assumption(
                assumption_id=f'range-{i + 1}-{end}', offer_id=item.offer_id, field=item.field, key=item.key,
                value=value, created_at=scenario.as_of, note=item.provenance),)))
    return sets


def _sensitivity(offers: Sequence[OfferBundle], scenarios: Sequence[Scenario],
                 protocol: Protocol) -> list[Table]:
    from ..decision import attendance_tie, sensitivity_grid

    grid = Table('sensitivity', ('scenario', 'office_days', 'inputs', 'top', 'eligible', 'unranked', 'review',
                                 'excluded'))
    costs = Table('attendance_costs', ('scenario', 'office_days', 'offer', 'recurring_idr', 'place', 'group'))
    ties = Table('attendance_ties', ('scenario', 'left', 'right', 'kind', 'office_days', 'in_range',
                                     'cheaper_below', 'cheaper_above'))
    done = set()
    for scenario in scenarios:
        # Scenarios that differ only in attendance give the same grid.
        same = scenario.to_dict()
        for name in ('scenario_id', 'version', 'office_days_per_month', 'office_days_by_month'):
            del same[name]
        key = canonical_json(same)
        if key in done:
            continue
        done.add(key)
        sets = _assumption_sets(scenario)
        points = iter(sensitivity_grid(offers, scenario, office_days=protocol.attendance_days,
                                       assumption_sets=[assumptions for _, assumptions in sets]))
        leaders = set()
        for days in protocol.attendance_days:
            for name, _ in sets:
                point = next(points)
                grid.add(scenario.scenario_id, days, name, point.eligible[0] if point.eligible else 'none',
                         point.eligible, point.unranked, point.review, point.excluded)
                if name != 'as_stated':
                    continue
                leaders.update(point.eligible[:1])
                for group in ('eligible', 'unranked', 'review', 'excluded'):
                    for place, offer_id in enumerate(getattr(point, group), 1):
                        costs.add(scenario.scenario_id, days, offer_id, point.recurring_idr[offer_id],
                                  place if group == 'eligible' else None, group)
        if scenario.objective == Objective.FASTEST_COMMUTE:
            continue
        by_id = {bundle.offer_id: bundle for bundle in offers}
        for left, right in combinations(sorted(leaders), 2):
            tie = attendance_tie(by_id[left], by_id[right], scenario)
            ties.add(scenario.scenario_id, left, right, tie.kind.value, tie.days, tie.in_range,
                     tie.cheaper_below, tie.cheaper_above)
    return [grid, costs, ties]
