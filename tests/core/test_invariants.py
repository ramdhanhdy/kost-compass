"""Properties that must hold for any offer, on seeded random invented offers."""

from dataclasses import replace
from random import Random
import unittest

from kost_compass.contracts import ComparisonResult
from kost_compass.decision import compare_offers, unknown_cost_threshold

from tests.core.test_decision_support import OPEN, assume, charge, everyone, make_offer

SEED = 20261226


def random_offer(rng, offer_id, complete=False):
    def amount(high):
        return rng.randrange(high) if complete or rng.random() < 0.75 else None

    interval = rng.choice((1, 1, 2, 3, 6))
    charges = [charge('rent', amount(3_000_000), cadence=rng.choice(('monthly', 'per_interval')))]
    if rng.random() < 0.4:
        start = rng.randint(1, 3)
        charges.append(charge('promo_rent', amount(2_000_000), from_month=start, to_month=start + rng.randrange(3)))
    if rng.random() < 0.7:
        charges.append(charge('deposit', amount(1_000_000), refundable=(
            'refundable' if complete else rng.choice(('refundable', 'nonrefundable', 'unknown')))))
    if rng.random() < 0.3:
        charges.append(charge('setup_fee', amount(300_000)))
    charges.append(charge('electricity', amount(400_000)))
    return make_offer(*charges, offer_id=offer_id, interval=interval, commitment=rng.choice((1, 3, 6)),
                      trip=(amount(20_000), amount(20_000)), minutes=(amount(60), amount(60)))


def random_scenario(rng, **changes):
    return replace(OPEN, **(dict(
        office_days_per_month=rng.randint(0, 22), recurring_budget_idr=rng.randrange(1_000_000, 4_000_000),
        move_in_limit_idr=rng.randrange(1_000_000, 9_000_000), max_roundtrip_minutes=rng.randint(20, 110)) | changes))


def single(offer, scenario):
    item, = everyone(compare_offers([offer], scenario))
    return item


def raise_amount(offer, charge_id, extra):
    changed = tuple(replace(c, amount_idr=c.amount_idr + extra) if c.charge_id == charge_id else c
                    for c in offer.offer.charges)
    return replace(offer, offer=replace(offer.offer, charges=changed))


class InvariantTests(unittest.TestCase):
    def setUp(self):
        self.rng = Random(SEED)

    def test_every_offer_is_in_one_group_and_no_failure_hides(self):
        for _ in range(40):
            offers = [random_offer(self.rng, f'o{i}') for i in range(6)]
            result = compare_offers(offers, random_scenario(self.rng))
            self.assertEqual(sorted(i.offer_id for i in everyone(result)), sorted(o.offer_id for o in offers))
            for item in result.eligible + result.unranked:
                self.assertLessEqual({str(gate.outcome) for gate in item.gates}, {'pass', 'disabled'})
            for item in result.review:
                self.assertNotIn('fail', [gate.outcome for gate in item.gates])
            self.assertEqual(ComparisonResult.from_json(result.to_json()), result)

    def test_cash_and_expense_reconcile(self):
        for _ in range(60):
            item = single(random_offer(self.rng, 'x', complete=True), random_scenario(self.rng))
            # A stay of six months ends on every interval used here, so nothing is prepaid.
            cash = item.due_at_signing_idr + sum(month.cash_out_idr for month in item.months)
            self.assertEqual(item.beyond_stay_idr, 0)
            # Totals are rounded one by one when a promotion replaces part of an interval price.
            self.assertAlmostEqual(cash, item.horizon_total_idr + item.refundable_deposit_idr, delta=4)

    def test_a_higher_charge_never_lowers_any_cost(self):
        fields = ('recurring_known_min_idr', 'due_at_signing_known_min_idr', 'horizon_known_min_idr')
        for _ in range(60):
            offer, scenario = random_offer(self.rng, 'x'), random_scenario(self.rng)
            before = single(offer, scenario)
            for item in offer.offer.charges:
                if item.amount_idr is None:
                    continue
                after = single(raise_amount(offer, item.charge_id, 50_000), scenario)
                for name in fields:
                    self.assertGreaterEqual(getattr(after, name), getattr(before, name), (item.charge_id, name))

    def test_a_tighter_cap_never_adds_an_eligible_room(self):
        for _ in range(40):
            offers = [random_offer(self.rng, f'o{i}') for i in range(6)]
            scenario = random_scenario(self.rng)
            loose = compare_offers(offers, scenario)
            passing = {i.offer_id for i in loose.eligible + loose.unranked}
            failing = {i.offer_id for i in loose.excluded}
            for name, value in (('recurring_budget_idr', scenario.recurring_budget_idr - 400_000),
                                ('move_in_limit_idr', scenario.move_in_limit_idr - 800_000),
                                ('max_roundtrip_minutes', scenario.max_roundtrip_minutes - 15),
                                ('max_commitment_months', 2)):
                tight = compare_offers(offers, replace(scenario, **{name: value}))
                self.assertLessEqual({i.offer_id for i in tight.eligible + tight.unranked}, passing, name)
                self.assertGreaterEqual({i.offer_id for i in tight.excluded}, failing, name)

    def test_a_refundable_deposit_changes_cash_only(self):
        for _ in range(40):
            offer = random_offer(self.rng, 'x', complete=True)
            if not any(c.category == 'deposit' for c in offer.offer.charges):
                continue
            scenario = random_scenario(self.rng, move_in_limit_idr=None)
            before = single(offer, scenario)
            after = single(raise_amount(offer, 'chg-deposit', 123_456), scenario)
            self.assertEqual(after.due_at_signing_idr - before.due_at_signing_idr, 123_456)
            self.assertEqual(after.refundable_deposit_idr - before.refundable_deposit_idr, 123_456)
            for name in ('recurring_idr', 'horizon_total_idr', 'beyond_stay_idr', 'months', 'status'):
                self.assertEqual(getattr(after, name), getattr(before, name), name)

    def test_attendance_changes_travel_only(self):
        for _ in range(40):
            offer = random_offer(self.rng, 'x', complete=True)
            route = offer.routes[0]
            scenario = random_scenario(self.rng, office_days_per_month=3)
            few, many = single(offer, scenario), single(offer, replace(scenario, office_days_per_month=10))
            trip = route.outbound_cost_idr + route.return_cost_idr
            self.assertEqual(many.recurring_idr - few.recurring_idr, 7 * trip)
            self.assertEqual(many.horizon_total_idr - few.horizon_total_idr, 6 * 7 * trip)
            self.assertEqual(many.due_at_signing_idr, few.due_at_signing_idr)

    def test_the_budget_threshold_is_exactly_the_boundary(self):
        checked = 0
        for _ in range(100):
            offer = make_offer(charge('rent', self.rng.randrange(1, 3_000_000), cadence='per_interval'),
                               charge('electricity'), interval=self.rng.choice((1, 3, 6)),
                               trip=(self.rng.randrange(20_000), 0))
            scenario = random_scenario(self.rng, move_in_limit_idr=None, max_roundtrip_minutes=None)
            found = unknown_cost_threshold(offer, scenario)
            if found is None:
                continue
            checked += 1
            for value, status in ((found.amount_idr, 'eligible'), (found.amount_idr + 1, 'excluded')):
                filled = replace(scenario, assumptions=(assume('charge.amount_idr', value, 'electricity'),))
                self.assertEqual(single(offer, filled).status, status)
        self.assertGreater(checked, 30)

    def test_removing_a_known_amount_never_improves_the_result(self):
        for _ in range(40):
            offer, scenario = random_offer(self.rng, 'x', complete=True), random_scenario(self.rng)
            before = single(offer, scenario)
            hidden = tuple(replace(c, amount_idr=None, status='unknown') if c.category == 'electricity' else c
                           for c in offer.offer.charges)
            after = single(replace(offer, offer=replace(offer.offer, charges=hidden)), scenario)
            self.assertIsNone(after.recurring_idr)
            self.assertNotEqual(after.status, 'eligible')
            self.assertLessEqual(after.recurring_known_min_idr, before.recurring_idr)


if __name__ == '__main__':
    unittest.main()
