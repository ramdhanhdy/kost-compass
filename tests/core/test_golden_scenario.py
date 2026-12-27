"""Golden scenario of the build handoff, section 04. Every value is invented.

``examples/demo/golden-scenario.json`` is the source of truth. The first class checks
its expansion into contract files; the rest are the acceptance tests of
``kost_compass.decision``.
"""

from dataclasses import replace
from datetime import datetime, timezone
from fractions import Fraction
import hashlib
from itertools import permutations
import json
from pathlib import Path
import unittest

from kost_compass.contracts import (
    Assumption, AssessmentStatus, ComparisonResult, EvidenceKind, EvidenceStatus, GateName, GateOutcome,
    Objective, ReasonCode, ThresholdKind, TieKind, Treatment, file_digest, read_offers, read_scenario,
)

ROOT = Path(__file__).resolve().parents[2]
DEMO = ROOT / 'examples' / 'demo'
GOLDEN_SHA256 = '1fe73eb8f4ab6de40b89d4191039beb09eef09076c1b7df6fbffc04afbe24f71'
SCENARIO_FILES = {20: 'office20.json', 4: 'office04.json'}


def assume(offer_id, field, key, value, assumption_id='asm-test'):
    return Assumption(assumption_id=assumption_id, offer_id=offer_id, field=field, key=key, value=value,
                      created_at=datetime(2026, 12, 26, 5, tzinfo=timezone.utc))


def with_assumption(scenario, *assumptions):
    return replace(scenario, assumptions=scenario.assumptions + assumptions)


def ids(assessments):
    return [item.offer_id for item in assessments]


class GoldenCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.golden = json.loads((DEMO / 'golden-scenario.json').read_text(encoding='utf-8'))
        cls.rows = {row['id']: row for row in cls.golden['offers']}
        cls.expected = {row['days']: row for row in cls.golden['expected']}
        cls.offers = read_offers(DEMO / 'offers.jsonl')
        cls.by_id = {offer.offer_id: offer for offer in cls.offers}
        cls.scenarios = {days: read_scenario(DEMO / name) for days, name in SCENARIO_FILES.items()}


class FixtureExpansionTests(GoldenCase):
    def test_golden_file_is_the_handoff_copy(self):
        data = (DEMO / 'golden-scenario.json').read_bytes().replace(b'\r\n', b'\n')
        self.assertEqual(hashlib.sha256(data).hexdigest(), GOLDEN_SHA256)

    def test_scenarios_match_the_golden_file(self):
        golden = self.golden['scenario']
        self.assertEqual(set(self.scenarios), set(self.expected))
        for days, scenario in self.scenarios.items():
            with self.subTest(days=days):
                self.assertEqual(scenario.data_kind, self.golden['kind'])
                self.assertEqual(scenario.office_days_per_month, days)
                for field in ('stay_months', 'recurring_budget_idr', 'move_in_limit_idr', 'max_roundtrip_minutes'):
                    self.assertEqual(getattr(scenario, field), golden[field], field)
                self.assertEqual('private_bathroom' in scenario.must_have, golden['requires_private_bathroom'])

    def test_offers_match_the_golden_file(self):
        self.assertEqual([offer.offer_id for offer in self.offers], list(self.rows))
        assumed = {(a.offer_id, a.key): a.value for a in self.scenarios[20].assumptions}
        for offer_id, row in self.rows.items():
            with self.subTest(offer=offer_id):
                bundle = self.by_id[offer_id]
                self.assertEqual(bundle.data_kind, 'synthetic')
                charges = {charge.category: charge for charge in bundle.offer.charges}
                self.assertEqual(charges['rent'].amount_idr, row['rent_idr'])
                self.assertEqual(charges['deposit'].amount_idr, row['deposit_idr'])
                self.assertEqual(charges['deposit'].refundable, 'refundable')
                self.assertEqual(charges['other'].amount_idr, row['other_monthly_idr'])
                promo = charges.get('promo_rent')
                self.assertEqual(promo.amount_idr if promo else None, row['promo_idr'])
                self.assertEqual(promo.to_month if promo else 0, row['promo_months'])
                electricity = charges['electricity']
                if electricity.treatment == Treatment.INCLUDED:
                    self.assertEqual(row['electricity_idr'], 0)
                else:
                    self.assertIsNone(electricity.amount_idr)
                    self.assertEqual(electricity.status, EvidenceStatus.UNKNOWN)
                    self.assertEqual(assumed.get((offer_id, 'electricity')), row['electricity_idr'])
                route, = bundle.routes
                self.assertEqual(route.roundtrip_minutes, row['trip_minutes'])
                self.assertEqual(route.outbound_cost_idr + route.return_cost_idr, row['trip_idr'])

    def test_quotes_and_pointers_lead_to_the_stated_values(self):
        for bundle in self.offers:
            text, = bundle.texts
            snippet = (DEMO / 'snippets' / f'{bundle.offer_id}.txt').read_text(encoding='utf-8')
            self.assertEqual(text.text, snippet)
            for claim in bundle.claims:
                with self.subTest(claim=claim.claim_id):
                    ref = claim.evidence_ref
                    if ref.kind == EvidenceKind.TEXT_SPAN:
                        self.assertEqual(snippet[ref.start:ref.end], ref.quote)
                        continue
                    data = (ROOT / ref.document).read_bytes()
                    self.assertEqual(file_digest(data), ref.sha256)
                    value = json.loads(data)
                    self.assertEqual(value['kind'], 'synthetic')
                    for part in ref.pointer.split('/')[1:]:
                        value = value[int(part)] if isinstance(value, list) else value[part]
                    self.assertEqual(value, claim.normalized_value)


class DecisionCase(GoldenCase):
    def setUp(self):
        # Imported here so that a missing package fails each test on its own.
        from kost_compass import decision
        self.decision = decision

    def compare(self, scenario, offers=None):
        return self.decision.compare_offers(self.offers if offers is None else offers, scenario)

    def find(self, result, offer_id):
        groups = result.eligible + result.unranked + result.review + result.excluded
        return next(item for item in groups if item.offer_id == offer_id)

    def fully_known(self, scenario):
        """All three assessments with C's electricity assumed, so that totals exist."""
        return self.compare(with_assumption(scenario, assume('C', 'charge.amount_idr', 'electricity', 150_000)))


class GoldenComparisonTests(DecisionCase):
    def test_expected_block_for_both_schedules(self):
        for days, expected in self.expected.items():
            with self.subTest(days=days):
                result = self.compare(self.scenarios[days])
                self.assertEqual(ids(result.eligible), expected['eligible_by_cost'])
                self.assertEqual(ids(result.review), expected['review'])
                self.assertEqual(result.excluded, ())
                self.assertEqual(result.unranked, ())
                for offer_id, amount in expected['recurring_idr'].items():
                    self.assertEqual(self.find(result, offer_id).recurring_idr, amount, offer_id)
                c = self.find(result, 'C')
                self.assertEqual(c.budget_threshold_idr, expected['c_max_electricity_idr'])
                self.assertEqual(c.budget_threshold_kind, ThresholdKind.SINGLE)

    def test_changing_only_attendance_reverses_the_order(self):
        scenario = self.scenarios[20]
        before = self.compare(scenario)
        after = self.compare(replace(scenario, office_days_per_month=4))
        self.assertEqual(ids(before.eligible), list(reversed(ids(after.eligible))))
        self.assertNotEqual(before.scenario_hash, after.scenario_hash)

    def test_output_has_the_frozen_minimum_and_round_trips(self):
        scenario = self.scenarios[20]
        result = self.compare(scenario)
        data = json.loads(result.to_json())
        self.assertEqual(ComparisonResult.from_dict(data), result)
        self.assertEqual(data['scenario_hash'], scenario.scenario_hash)
        self.assertEqual(data['data_kind'], 'synthetic')
        self.assertEqual([(o['offer_id'], o['recurring_idr']) for o in data['eligible']],
                         [('B', 2_500_000), ('A', 2_700_000)])
        self.assertEqual([(o['offer_id'], o['recurring_idr'], o['budget_threshold_idr']) for o in data['review']],
                         [('C', None, 360_000)])
        self.assertEqual(data['excluded'], [])

    def test_b_saves_money_and_minutes_against_a_in_steady_state(self):
        result = self.compare(self.scenarios[20])
        a, b = self.find(result, 'A'), self.find(result, 'B')
        self.assertEqual(a.recurring_idr - b.recurring_idr, 200_000)
        self.assertEqual(a.commute.monthly_minutes - b.commute.monthly_minutes, 1_000)

    def test_recurring_spend_ties_at_ten_office_days(self):
        scenario = self.scenarios[20]
        tie = self.decision.attendance_tie(self.by_id['A'], self.by_id['B'], scenario)
        self.assertEqual(tie.kind, TieKind.CROSSING)
        self.assertEqual(tie.objective, Objective.RECURRING)
        self.assertEqual(tie.days, Fraction(10))
        self.assertTrue(tie.in_range)
        self.assertEqual((tie.cheaper_below, tie.cheaper_above), ('A', 'B'))
        result = self.compare(replace(scenario, office_days_per_month=10))
        self.assertEqual(self.find(result, 'A').recurring_idr, self.find(result, 'B').recurring_idr)

    def test_six_month_average_ties_at_six_and_two_thirds_days(self):
        scenario = replace(self.scenarios[20], objective=Objective.HORIZON_AVERAGE)
        tie = self.decision.attendance_tie(self.by_id['A'], self.by_id['B'], scenario)
        self.assertEqual(tie.objective, Objective.HORIZON_AVERAGE)
        self.assertEqual(tie.days, Fraction(20, 3))
        self.assertEqual((tie.cheaper_below, tie.cheaper_above), ('A', 'B'))

    def test_promotion_is_worth_four_hundred_thousand_once(self):
        b = self.find(self.compare(self.scenarios[20]), 'B')
        first, *later = b.months
        self.assertEqual(len(b.months), 6)
        self.assertEqual(first.expense_idr, 2_100_000)
        self.assertEqual({month.expense_idr for month in later}, {b.recurring_idr})
        self.assertEqual(later[0].expense_idr - first.expense_idr, 400_000)

    def test_b_signing_cash_and_six_month_spend(self):
        b = self.find(self.compare(self.scenarios[20]), 'B')
        self.assertEqual(b.due_at_signing_idr, 2_600_000)
        self.assertEqual(b.refundable_deposit_idr, 700_000)
        self.assertEqual(b.horizon_total_idr, 14_600_000)
        self.assertEqual(Fraction(b.horizon_total_idr, b.stay_months), Fraction(7_300_000, 3))
        self.assertEqual(b.horizon_average_idr, 2_433_333)
        # Month one rent was paid at signing and must not be paid a second time.
        cash = b.due_at_signing_idr + sum(month.cash_out_idr for month in b.months)
        self.assertEqual(cash, b.horizon_total_idr + b.refundable_deposit_idr)

    def test_c_known_minimum_at_twenty_days(self):
        c = self.find(self.compare(self.scenarios[20]), 'C')
        self.assertEqual(c.recurring_known_min_idr, 2_340_000)
        self.assertIsNone(c.recurring_idr)
        self.assertIsNone(c.horizon_total_idr)
        self.assertIn(ReasonCode.COST_UNKNOWN, [reason.code for reason in c.reasons])

    def test_c_fits_the_cap_at_360000_and_fails_one_rupiah_above(self):
        scenario = self.scenarios[20]
        fits = self.compare(with_assumption(scenario, assume('C', 'charge.amount_idr', 'electricity', 360_000)))
        self.assertEqual(self.find(fits, 'C').recurring_idr, 2_700_000)
        self.assertEqual(self.find(fits, 'C').status, AssessmentStatus.ELIGIBLE)
        over = self.compare(with_assumption(scenario, assume('C', 'charge.amount_idr', 'electricity', 360_001)))
        c = self.find(over, 'C')
        self.assertEqual(c.status, AssessmentStatus.EXCLUDED)
        self.assertEqual([reason.code for reason in c.reasons], [ReasonCode.RECURRING_OVER_BUDGET])

    def test_c_beats_b_only_below_160000(self):
        scenario = self.scenarios[20]
        cap = self.decision.unknown_cost_threshold(self.by_id['C'], scenario)
        rival = self.decision.unknown_cost_threshold(self.by_id['C'], scenario, against=self.by_id['B'])
        self.assertEqual((cap.amount_idr, cap.inclusive, cap.against_offer_id), (360_000, True, None))
        self.assertEqual((rival.amount_idr, rival.inclusive, rival.against_offer_id), (160_000, False, 'B'))
        for electricity, cheapest in ((159_999, 'C'), (160_001, 'B')):
            with self.subTest(electricity=electricity):
                result = self.compare(with_assumption(
                    scenario, assume('C', 'charge.amount_idr', 'electricity', electricity)))
                self.assertEqual(result.eligible[0].offer_id, cheapest)

    def test_unknown_electricity_text(self):
        c = self.find(self.compare(self.scenarios[20]), 'C')
        self.assertEqual(c.budget_threshold_text, 'Batas listrik agar sesuai anggaran Rp360.000/bulan')
        self.assertEqual(c.next_question.action, 'Tanyakan biaya listrik bulanan')

    def test_c_becomes_cheapest_when_the_user_enters_150000(self):
        result = self.fully_known(self.scenarios[20])
        self.assertEqual(ids(result.eligible), ['C', 'B', 'A'])
        c = result.eligible[0]
        self.assertEqual(c.recurring_idr, 2_490_000)
        self.assertIsNone(c.budget_threshold_idr)
        self.assertIn('asm-test', c.assumption_ids)
        line = next(line for line in c.ordinary_lines if line.category == 'electricity')
        self.assertEqual(line.status, EvidenceStatus.USER_ASSUMED)
        # The observation is still unknown, so dropping the assumption restores the review.
        charge = next(charge for charge in self.by_id['C'].offer.charges if charge.category == 'electricity')
        self.assertIsNone(charge.amount_idr)
        self.assertEqual(ids(self.compare(self.scenarios[20]).review), ['C'])

    def test_sixty_minute_cap_excludes_a_even_at_four_days(self):
        for days, scenario in self.scenarios.items():
            with self.subTest(days=days):
                result = self.compare(replace(scenario, max_roundtrip_minutes=60))
                self.assertEqual(ids(result.excluded), ['A'])
                a = result.excluded[0]
                self.assertEqual([reason.code for reason in a.reasons], [ReasonCode.COMMUTE_TOO_LONG])
                gate = next(gate for gate in a.gates if gate.gate == GateName.COMMUTE_TIME)
                self.assertEqual((gate.outcome, gate.observed, gate.limit), (GateOutcome.FAIL, 80, 60))

    def test_signing_cap_of_2500000_excludes_b(self):
        for days, scenario in self.scenarios.items():
            with self.subTest(days=days):
                result = self.compare(replace(scenario, move_in_limit_idr=2_500_000))
                # C also needs 2,600,000: rent 2,100,000 and deposit 500,000. Its unknown
                # electricity cannot rescue a proven failure.
                self.assertEqual(ids(result.excluded), ['B', 'C'])
                for item in result.excluded:
                    self.assertEqual(item.due_at_signing_idr, 2_600_000)
                    self.assertIn(ReasonCode.MOVE_IN_OVER_LIMIT, [reason.code for reason in item.reasons])
                self.assertEqual(ids(result.eligible), ['A'])

    def test_equal_cost_sorts_by_travel_time_then_offer_id(self):
        tied = self.compare(replace(self.scenarios[20], office_days_per_month=10))
        self.assertEqual(ids(tied.eligible), ['B', 'A'])
        b = self.by_id['B']
        twin = replace(b, offer=replace(b.offer, offer_id='B2'))
        for order in permutations((twin, *self.offers)):
            result = self.compare(self.scenarios[20], order)
            self.assertEqual(ids(result.eligible), ['B', 'B2', 'A'])

    def test_pareto_view_differs_from_the_cost_sort(self):
        # At four days A is cheapest and B is faster, so both are efficient.
        four = self.compare(self.scenarios[4])
        self.assertEqual(ids(four.eligible), ['A', 'B'])
        self.assertEqual(set(four.pareto_offer_ids), {'A', 'B'})
        self.assertEqual(four.dominated, ())
        # At twenty days A stays in the cost sort but B is cheaper and faster.
        twenty = self.compare(self.scenarios[20])
        self.assertEqual(ids(twenty.eligible), ['B', 'A'])
        self.assertEqual(twenty.pareto_offer_ids, ('B',))
        dominance, = twenty.dominated
        self.assertEqual((dominance.offer_id, dominance.by_offer_id), ('A', 'B'))
        # Total stay: A 16,200,000 against B 14,600,000. Round trip: 80 against 30 minutes.
        self.assertEqual((dominance.saves_idr, dominance.saves_minutes), (1_600_000, 50))

    def test_attendance_grid_matches_single_comparisons(self):
        grid = self.decision.sensitivity_grid(self.offers, self.scenarios[20], office_days=(4, 10, 20))
        self.assertEqual([point.office_days_per_month for point in grid], [4, 10, 20])
        self.assertEqual([point.eligible for point in grid], [('A', 'B'), ('B', 'A'), ('B', 'A')])
        self.assertEqual(grid[2].recurring_idr, self.expected[20]['recurring_idr'])


if __name__ == '__main__':
    unittest.main()
