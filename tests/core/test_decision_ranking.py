"""Gates, groups, order, Pareto set, thresholds, ties and grid. Invented data."""

from dataclasses import replace
from datetime import timedelta
from fractions import Fraction
from itertools import permutations
from random import Random
import unittest

from kost_compass.contracts import ContractError, Location, TravelPass
from kost_compass.decision import attendance_tie, compare_offers, sensitivity_grid, unknown_cost_threshold

from tests.core.test_decision_support import OFFERS, OFFICE20, OPEN, assume, charge, codes, everyone, make_offer


def ids(items):
    return [item.offer_id for item in items]


def simple(offer_id, rent, minutes=20, **changes):
    return make_offer(charge('rent', rent), offer_id=offer_id, minutes=(minutes, minutes), **changes)


class GateTests(unittest.TestCase):
    def check(self, offer, **changes):
        item, = everyone(compare_offers([offer], replace(OPEN, **changes)))
        return item

    def test_gates_that_were_not_requested_are_disabled(self):
        item = self.check(simple('X', 1))
        self.assertEqual([str(g.gate) for g in item.gates], [
            'recurring_budget', 'move_in_cash', 'commitment', 'facility', 'freshness', 'commute_time', 'availability'])
        self.assertEqual({str(g.outcome) for g in item.gates}, {'disabled'})

    def test_facility(self):
        for present, status in ((True, 'eligible'), (False, 'excluded'), (None, 'review')):
            with self.subTest(present=present):
                item = self.check(simple('X', 1, bathroom=present), must_have=('private_bathroom',))
                self.assertEqual(item.status, status)
        item = self.check(simple('X', 1), must_have=('private_bathroom', 'kitchen'))
        self.assertEqual([(r.code, r.item) for r in item.reasons], [('facility_unknown', 'kitchen')])
        self.assertEqual(item.next_question.item, 'kitchen')

    def test_availability(self):
        for state, status in (('available', 'eligible'), ('full', 'excluded'), ('unknown', 'review')):
            with self.subTest(state=state):
                item = self.check(simple('X', 1, availability=state), require_advertised_available=True)
                self.assertEqual(item.status, status)

    def test_freshness_boundary_and_future_observation(self):
        observed = OFFERS['A'].observations[0].observed_at
        for age, status in ((timedelta(days=30), 'eligible'), (timedelta(days=31), 'excluded'),
                            (timedelta(seconds=-1), 'review')):
            with self.subTest(age=age):
                item = self.check(simple('X', 1), as_of=observed + age, max_evidence_age_days=30)
                self.assertEqual(item.status, status)

    def test_straight_line_distance_is_context_only(self):
        def place(location_id, lat, precision):
            return Location(location_id=location_id, lat=lat, lon=106.8, precision=precision, source='simulasi')

        office = replace(OPEN.destination, location=place('office', -6.2, 'address'))
        offer = simple('X', 1, minutes=None)
        for precision, distance in (('property', 11.12), ('area', None)):
            with self.subTest(precision=precision):
                pinned = replace(offer, location=place('home', -6.3, precision),
                                 property=replace(offer.property, location_id='home'))
                item = self.check(pinned, destination=office, max_roundtrip_minutes=60)
                self.assertEqual(item.status, 'review')  # a short distance never answers the time gate
                if distance is None:
                    self.assertIsNone(item.commute.straight_line_km)
                else:
                    self.assertAlmostEqual(item.commute.straight_line_km, distance, places=2)

    def test_commitment_limit(self):
        self.assertEqual(self.check(simple('X', 1, commitment=3), max_commitment_months=3).status, 'eligible')
        self.assertEqual(codes(self.check(simple('X', 1, commitment=4), max_commitment_months=3).reasons),
                         ['commitment_too_long'])
        self.assertEqual(codes(self.check(simple('X', 1, commitment=None), max_commitment_months=3).reasons),
                         ['commitment_unknown'])
        # A known interval above the limit fails although the commitment is unknown.
        self.assertEqual(self.check(simple('X', 1, commitment=None, interval=4), max_commitment_months=3).status,
                         'excluded')

    def test_conflicting_cost_is_a_conflict(self):
        offer = make_offer(charge('rent', 1_000_000), charge('electricity', status='conflicting'))
        item = self.check(offer, recurring_budget_idr=2_000_000)
        self.assertEqual((item.status, item.gates[0].outcome), ('review', 'conflict'))
        self.assertEqual(codes(item.reasons), ['conflicting_evidence'])

    def test_proven_failure_wins_and_still_reports_the_unknown(self):
        offer = make_offer(charge('rent', 1_000_001), charge('electricity'))
        item = self.check(offer, recurring_budget_idr=1_000_000)
        self.assertEqual((item.status, codes(item.reasons)), ('excluded', ['recurring_over_budget']))
        self.assertIn('cost_unknown', codes(item.flags))
        self.assertIsNone(item.budget_threshold_idr)

    def test_fractional_rent_is_compared_exactly(self):
        # 10,000,001 / 3 is above 3,333,333 but is stored as 3,333,334.
        offer = make_offer(charge('rent', 10_000_001, cadence='per_interval'), interval=3)
        self.assertEqual(self.check(offer, recurring_budget_idr=3_333_333).status, 'excluded')
        self.assertEqual(self.check(offer, recurring_budget_idr=3_333_334).status, 'eligible')


class OrderTests(unittest.TestCase):
    def test_input_order_does_not_change_the_result(self):
        offers = [simple('b', 100), simple('a', 100), simple('c', 100, minutes=10), simple('d', 90),
                  make_offer(charge('rent'), offer_id='e'), simple('f', 100, minutes=None)]
        orders = Random(20261226).sample(list(permutations(offers)), 40)
        results = {compare_offers(order, OPEN).to_json() for order in orders}
        self.assertEqual(len(results), 1)
        result = compare_offers(offers, OPEN)
        self.assertEqual(ids(result.eligible), ['d', 'c', 'a', 'b', 'f'])  # unknown time sorts last
        self.assertEqual(ids(result.unranked), ['e'])
        self.assertEqual(codes(result.unranked[0].reasons), ['objective_missing', 'cost_unknown'])

    def test_objectives(self):
        promo = make_offer(charge('rent', 110), charge('promo_rent', 10, to_month=2), offer_id='promo')
        plain = simple('plain', 100, minutes=15)
        self.assertEqual(ids(compare_offers([promo, plain], OPEN).eligible), ['plain', 'promo'])
        average = replace(OPEN, objective='horizon_average')
        self.assertEqual(ids(compare_offers([promo, plain], average).eligible), ['promo', 'plain'])
        fastest = replace(OPEN, objective='fastest_commute')
        lost = simple('lost', 1, minutes=None)
        result = compare_offers([promo, plain, lost], fastest)
        self.assertEqual((ids(result.eligible), ids(result.unranked)), (['plain', 'promo'], ['lost']))

    def test_horizon_objective_counts_rent_after_the_stay(self):
        yearly = simple('yearly', 90, interval=12, commitment=12)
        monthly = simple('monthly', 100)
        scenario = replace(OPEN, objective='horizon_average', max_commitment_months=12)
        self.assertEqual(ids(compare_offers([yearly, monthly], scenario).eligible), ['monthly', 'yearly'])

    def test_no_offers_and_no_feasible_offer(self):
        empty = compare_offers([], OPEN)
        self.assertEqual((everyone(empty), empty.pareto_offer_ids), ((), ()))
        none = compare_offers(list(OFFERS.values()), replace(OFFICE20, recurring_budget_idr=1))
        self.assertEqual((ids(none.excluded), none.eligible, none.pareto_offer_ids), (['A', 'B', 'C'], (), ()))

    def test_input_errors(self):
        a = simple('a', 1)
        real = replace(a, data_kind='real', offer=replace(a.offer, offer_id='r'),
                       observations=tuple(replace(o, data_kind='real') for o in a.observations))
        for offers, code in (([a, a], 'duplicate_id'), ([a, real], 'mixed_data_kinds')):
            with self.subTest(code=code), self.assertRaises(ContractError) as caught:
                compare_offers(offers, OPEN)
            self.assertEqual([e.code for e in caught.exception.errors], [code])

    def test_pareto_keeps_ties_and_never_rewards_missing_values(self):
        offers = [simple('fast', 200, 5), simple('slow', 100, 30), simple('slow2', 100, 30),
                  simple('worse', 200, 30), simple('same-time', 210, 5), simple('no-time', 1, None)]
        result = compare_offers(offers, OPEN)
        self.assertEqual(result.pareto_offer_ids, ('slow', 'slow2', 'fast'))
        self.assertEqual([(d.offer_id, d.by_offer_id, d.saves_idr, d.saves_minutes) for d in result.dominated],
                         [('worse', 'slow', 600, 0), ('same-time', 'fast', 60, 0)])


class ThresholdTests(unittest.TestCase):
    def test_several_unknown_costs_share_one_allowance(self):
        offer = make_offer(charge('rent', 1_000_000), charge('electricity', amount_min_idr=50_000), charge('water'))
        found = unknown_cost_threshold(offer, replace(OPEN, recurring_budget_idr=1_300_000))
        self.assertEqual((found.kind, found.amount_idr, found.items),
                         ('combined', 300_000, ('chg-electricity', 'chg-water')))
        self.assertEqual(found.text, 'Batas gabungan listrik dan air agar sesuai anggaran Rp300.000/bulan')

    def test_no_threshold_without_a_question_to_answer(self):
        known, unknown = simple('k', 100), make_offer(charge('rent', 100), charge('water'))
        budget = replace(OPEN, recurring_budget_idr=1_000)
        self.assertIsNone(unknown_cost_threshold(known, budget))
        self.assertIsNone(unknown_cost_threshold(unknown, OPEN))
        self.assertIsNone(unknown_cost_threshold(unknown, budget, against=unknown))
        self.assertIsNone(unknown_cost_threshold(unknown, budget, against=simple('low', 99)))
        self.assertIsNone(unknown_cost_threshold(unknown, budget, against=simple('same', 100)))

    def test_fractional_rival_threshold_stays_correct_for_whole_rupiah(self):
        rival = make_offer(charge('rent', 301, cadence='per_interval'), interval=3, offer_id='r')  # 100 1/3
        offer = make_offer(charge('rent', 50), charge('water'))
        limit = unknown_cost_threshold(offer, OPEN, against=rival).amount_idr
        self.assertEqual(limit, 51)
        for water, first in ((limit - 1, 'X'), (limit, 'r')):
            scenario = replace(OPEN, assumptions=(assume('charge.amount_idr', water, 'water'),))
            self.assertEqual(compare_offers([offer, rival], scenario).eligible[0].offer_id, first)


class TieTests(unittest.TestCase):
    def test_parallel_identical_unresolved_and_out_of_range(self):
        a, b = simple('a', 100, trip=(1, 1)), simple('b', 150, trip=(1, 1))
        parallel = attendance_tie(a, b, OPEN)
        self.assertEqual((parallel.kind, parallel.cheaper_below, parallel.days), ('parallel', 'a', None))
        self.assertEqual(attendance_tie(a, simple('c', 100, trip=(2, 0)), OPEN).kind, 'identical')
        self.assertEqual(attendance_tie(a, make_offer(charge('rent')), OPEN).kind, 'unresolved')
        far = attendance_tie(a, simple('d', 200, trip=(0, 1)), OPEN)
        self.assertEqual((far.days, far.in_range, far.cheaper_below, far.cheaper_above), (100, False, 'a', 'd'))

    def test_fastest_commute_has_no_cost_tie(self):
        with self.assertRaises(ContractError):
            attendance_tie(simple('a', 1), simple('b', 2), replace(OPEN, objective='fastest_commute'))

    def test_pass_that_is_free_at_zero_days_is_checked_with_the_full_ledger(self):
        # From one day up: pass 500 + 300 flat, against 400 + 100 per day. They tie at 4 days,
        # but with no office day the pass offer costs 300 and is the cheaper one.
        flat = simple('pass', 300, trip=(50, 50), travel_pass=TravelPass(
            monthly_idr=500, covers='both', payable_at_zero_days=False))
        trips = simple('trips', 400, trip=(50, 50))
        found = attendance_tie(flat, trips, OPEN)
        self.assertEqual((found.days, found.cheaper_below, found.cheaper_above), (Fraction(4), None, 'pass'))
        grid = sensitivity_grid([flat, trips], OPEN, office_days=(0, 3, 5))
        self.assertEqual([point.eligible[0] for point in grid], ['pass', 'trips', 'pass'])


class GridTests(unittest.TestCase):
    def test_attendance_is_the_outer_loop_and_sets_replace_the_same_target(self):
        cheap = (assume('charge.amount_idr', 0, 'electricity', 'A'),)
        grid = sensitivity_grid(list(OFFERS.values()), OFFICE20, office_days=(4, 20), assumption_sets=((), cheap))
        self.assertEqual([(p.office_days_per_month, p.recurring_idr['A']) for p in grid],
                         [(4, 2_220_000), (4, 2_020_000), (20, 2_700_000), (20, 2_500_000)])
        self.assertEqual((grid[0].assumptions, grid[1].assumptions), ((), cheap))

    def test_monthly_schedule_is_ignored(self):
        scenario = replace(OPEN, office_days_by_month=(1,) * 6, objective='horizon_average')
        late = simple('late', 100, trip=(0, 10))
        near = simple('near', 150)
        grid = sensitivity_grid([late, near], scenario, office_days=(4, 6))
        self.assertEqual([point.eligible[0] for point in grid], ['late', 'near'])


if __name__ == '__main__':
    unittest.main()
