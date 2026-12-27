"""Payment ledger: rent schedules, one-time charges, travel and unknown amounts. Invented data."""

from dataclasses import replace
import unittest

from kost_compass.contracts import ContractError, TravelPass
from kost_compass.decision import compare_offers

from tests.core.test_decision_support import OPEN, assume, charge, codes, everyone, make_offer, months


def assess(offer, scenario=OPEN, **changes):
    item, = everyone(compare_offers([offer], replace(scenario, **changes)))
    return item


class RentScheduleTests(unittest.TestCase):
    def assertReconciles(self, item, prepaid=0):
        cash = item.due_at_signing_idr + sum(month.cash_out_idr for month in item.months)
        self.assertEqual(cash, item.horizon_total_idr + item.refundable_deposit_idr + prepaid)
        self.assertEqual(sum(month.expense_idr for month in item.months), item.horizon_total_idr)

    def test_quarterly_payment_covers_three_months_at_signing(self):
        item = assess(make_offer(charge('rent', 1_000_000), charge('deposit', 400_000), interval=3))
        self.assertEqual(item.due_at_signing_idr, 3_400_000)
        self.assertEqual([m.cash_out_idr for m in item.months], [0, 0, 0, 3_000_000, 0, 0])
        self.assertEqual((item.horizon_total_idr, item.beyond_stay_idr), (6_000_000, 0))
        self.assertReconciles(item)

    def test_stay_ending_inside_an_interval_leaves_prepaid_rent(self):
        item = assess(make_offer(charge('rent', 1_000_000), interval=4))
        self.assertEqual((item.horizon_total_idr, item.beyond_stay_idr), (6_000_000, 2_000_000))
        self.assertReconciles(item, prepaid=2_000_000)

    def test_annual_price_is_divided_exactly_and_paid_whole(self):
        yearly = make_offer(charge('rent', 20_000_000, cadence='per_interval'), interval=12, commitment=12)
        item = assess(yearly)
        self.assertEqual(item.recurring_idr, 1_666_667)
        self.assertEqual(item.horizon_total_idr, 10_000_000)  # not 6 x 1,666,667
        self.assertEqual((item.due_at_signing_idr, item.beyond_stay_idr), (20_000_000, 10_000_000))
        self.assertEqual((item.status, codes(item.reasons)), ('review', ['commitment_beyond_stay']))
        accepted = assess(yearly, max_commitment_months=12)
        self.assertEqual(accepted.status, 'eligible')
        self.assertIn('commitment_beyond_stay', codes(accepted.flags))

    def test_annual_price_with_unknown_interval_has_no_monthly_price(self):
        item = assess(make_offer(charge('rent', 20_000_000, cadence='per_interval'), interval=None))
        self.assertIsNone(item.recurring_idr)
        self.assertEqual(item.recurring_known_min_idr, 0)
        self.assertEqual(item.due_at_signing_idr, 20_000_000)
        self.assertEqual([c.item for c in item.unknown_costs], ['chg-rent'])

    def test_long_commitment_is_owed_after_the_stay_in_whole_intervals(self):
        item = assess(make_offer(charge('rent', 1_000_000), interval=3, commitment=7))
        self.assertEqual((item.commitment_months, item.beyond_stay_idr), (7, 3_000_000))
        huge = assess(make_offer(charge('rent', 1), commitment=10**12))
        self.assertEqual(huge.beyond_stay_idr, 10**12 - 6)

    def test_promotion_inside_a_prepaid_interval(self):
        item = assess(make_offer(charge('rent', 1_000_000), charge('promo_rent', 700_000, to_month=2), interval=3))
        self.assertEqual(item.due_at_signing_idr, 2_400_000)
        self.assertEqual((item.recurring_idr, item.horizon_total_idr), (1_000_000, 5_400_000))
        self.assertIn('promo_applied', codes(item.flags))
        self.assertReconciles(item)

    def test_zero_promotion_is_a_known_free_month(self):
        item = assess(make_offer(charge('rent', 1_000_000), charge('promo_rent', 0, to_month=1)))
        self.assertEqual((item.due_at_signing_idr, item.horizon_total_idr), (0, 5_000_000))

    def test_uncertain_promotion_keeps_the_ordinary_month_and_opens_the_total(self):
        for change in ({'promo_eligibility': 'unknown', 'to_month': 1}, {'to_month': None}):
            with self.subTest(change=change):
                item = assess(make_offer(charge('rent', 1_000_000), charge('promo_rent', 700_000, **change)))
                self.assertEqual(item.recurring_idr, 1_000_000)
                self.assertIsNone(item.horizon_total_idr)
                self.assertIn('promo_eligibility_unknown', codes(item.flags))
        ineligible = assess(make_offer(charge('rent', 1_000_000), charge(
            'promo_rent', 700_000, to_month=1, promo_eligibility='ineligible')))
        self.assertEqual(ineligible.horizon_total_idr, 6_000_000)

    def test_promotion_without_an_ordinary_price_leaves_later_months_unknown(self):
        item = assess(make_offer(charge('promo_rent', 700_000, to_month=1)))
        self.assertEqual(item.months[0].expense_idr, 700_000)
        self.assertIsNone(item.months[1].expense_idr)
        self.assertIsNone(item.recurring_idr)

    def test_unknown_due_date_leaves_only_signing_cash_open(self):
        item = assess(make_offer(charge('rent', 1_000_000, due_at='unknown')), move_in_limit_idr=900_000)
        self.assertIsNone(item.due_at_signing_idr)
        self.assertEqual(item.horizon_total_idr, 6_000_000)
        self.assertEqual((item.status, codes(item.reasons)), ('review', ['move_in_unknown']))
        roomy = assess(make_offer(charge('rent', 1_000_000, due_at='unknown')), move_in_limit_idr=1_000_000)
        self.assertEqual(roomy.status, 'eligible')  # even the largest possible payment fits


class ChargeTests(unittest.TestCase):
    def test_setup_fee_is_spent_once_and_deposit_is_only_held(self):
        plain = assess(make_offer(charge('rent', 1_000_000)))
        item = assess(make_offer(charge('rent', 1_000_000), charge('setup_fee', 150_000), charge('deposit', 500_000)))
        self.assertEqual(item.recurring_idr, plain.recurring_idr)
        self.assertEqual(item.horizon_total_idr - plain.horizon_total_idr, 150_000)
        self.assertEqual(item.due_at_signing_idr - plain.due_at_signing_idr, 650_000)
        self.assertEqual(item.refundable_deposit_idr, 500_000)

    def test_unknown_refundability_is_a_range_not_a_guess(self):
        item = assess(make_offer(charge('rent', 1_000_000), charge('deposit', 500_000, refundable='unknown')))
        self.assertEqual(item.due_at_signing_idr, 1_500_000)
        self.assertEqual((item.horizon_total_idr, item.horizon_known_min_idr), (None, 6_000_000))
        self.assertIsNone(item.refundable_deposit_idr)
        self.assertIn('refundability_unknown', codes(item.flags))

    def test_included_is_zero_but_capped_excess_is_unknown(self):
        included = assess(make_offer(charge('rent', 1_000_000), charge('electricity', treatment='included')))
        self.assertEqual(included.recurring_idr, 1_000_000)
        capped = make_offer(charge('rent', 1_000_000), charge(
            'electricity', treatment='capped', included_in='chg-rent', conditions='Sampai 50 kWh (simulasi)'))
        self.assertIsNone(assess(capped).recurring_idr)
        supplied = assess(capped, assumptions=(assume('charge.amount_idr', 80_000, 'electricity'),))
        self.assertEqual(supplied.recurring_idr, 1_080_000)

    def test_inclusion_in_a_promotion_ends_with_the_promotion(self):
        item = assess(make_offer(
            charge('rent', 1_000_000), charge('promo_rent', 900_000, to_month=1),
            charge('electricity', treatment='included', included_in='chg-promo_rent')))
        self.assertEqual(item.months[0].expense_idr, 900_000)
        self.assertIsNone(item.recurring_idr)

    def test_missing_required_category_is_unknown_not_free(self):
        item = assess(make_offer(charge('rent', 1_000_000)), required_charges=('rent', 'electricity', 'deposit'))
        self.assertIsNone(item.recurring_idr)
        self.assertEqual({c.item for c in item.unknown_costs}, {'electricity', 'deposit'})
        self.assertIsNone(item.due_at_signing_idr)

    def test_rent_marked_not_applicable_is_not_a_free_room(self):
        item = assess(make_offer(charge('rent', treatment='not_applicable', status='not_applicable')))
        self.assertIsNone(item.recurring_idr)

    def test_bounds_decide_only_what_they_prove(self):
        offer = make_offer(charge('rent', 1_000_000), charge(
            'electricity', amount_min_idr=100_000, amount_max_idr=200_000))
        for budget, status in ((1_099_999, 'excluded'), (1_100_000, 'review'), (1_199_999, 'review'),
                               (1_200_000, 'unranked')):
            with self.subTest(budget=budget):
                result = compare_offers([offer], replace(OPEN, recurring_budget_idr=budget))
                self.assertEqual([item.offer_id for item in getattr(result, status)], ['X'])

    def test_parking_per_office_day_follows_attendance(self):
        offer = make_offer(charge('rent', 1_000_000), charge('parking', 5_000, cadence='per_office_day'))
        self.assertEqual(assess(offer).recurring_idr, 1_100_000)
        self.assertEqual(assess(offer, office_days_per_month=0).recurring_idr, 1_000_000)


class TravelTests(unittest.TestCase):
    def test_monthly_schedule_drives_the_ledger_but_not_the_ordinary_month(self):
        item = assess(make_offer(charge('rent', 1_000_000), trip=(6_000, 4_000)),
                      office_days_by_month=(0, 5, 10, 15, 20, 22))
        self.assertEqual([m.expense_idr - 1_000_000 for m in item.months],
                         [0, 50_000, 100_000, 150_000, 200_000, 220_000])
        self.assertEqual(item.recurring_idr, 1_200_000)

    def test_pass_replaces_only_the_legs_it_covers(self):
        def pass_offer(covers, at_zero):
            return make_offer(charge('rent', 1_000_000), trip=(6_000, 4_000), travel_pass=TravelPass(
                monthly_idr=90_000, covers=covers, payable_at_zero_days=at_zero))
        self.assertEqual(assess(pass_offer('both', False)).recurring_idr, 1_090_000)
        self.assertEqual(assess(pass_offer('outbound', False)).recurring_idr, 1_170_000)
        self.assertEqual(assess(pass_offer('both', False), office_days_per_month=0).recurring_idr, 1_000_000)
        self.assertEqual(assess(pass_offer('both', True), office_days_per_month=0).recurring_idr, 1_090_000)

    def test_missing_leg_is_never_doubled(self):
        offer = make_offer(charge('rent', 1_000_000), trip=(6_000, None), minutes=(30, None))
        item = assess(offer, max_roundtrip_minutes=60)
        self.assertIsNone(item.recurring_idr)
        self.assertEqual(item.recurring_known_min_idr, 1_120_000)
        self.assertIsNone(item.commute.roundtrip_minutes)
        self.assertEqual(item.status, 'review')
        filled = assess(offer, max_roundtrip_minutes=60, assumptions=(
            assume('route.return_minutes', 30), assume('route.return_cost_idr', 4_000)))
        self.assertEqual((filled.recurring_idr, filled.commute.roundtrip_minutes), (1_200_000, 60))
        self.assertEqual((filled.status, filled.commute.quality), ('eligible', 'user_estimate'))

    def test_route_needs_the_right_destination_or_four_assumptions(self):
        offer = make_offer(charge('rent', 1_000_000), trip=(6_000, 4_000), destination_id='elsewhere')
        self.assertIsNone(assess(offer).recurring_idr)
        home = assess(offer, office_days_per_month=0, max_roundtrip_minutes=60)
        self.assertEqual((home.status, home.recurring_idr), ('eligible', 1_000_000))
        legs = (assume('route.outbound_minutes', 10), assume('route.return_minutes', 12),
                assume('route.outbound_cost_idr', 1_000), assume('route.return_cost_idr', 2_000))
        self.assertIsNone(assess(offer, assumptions=legs[:3]).recurring_idr)
        made = assess(offer, assumptions=legs)
        self.assertEqual((made.recurring_idr, made.commute.roundtrip_minutes), (1_060_000, 22))

    def test_latest_route_wins_then_the_lowest_id(self):
        offer = make_offer(charge('rent', 1_000_000), trip=(1_000, 1_000))
        old = offer.routes[0]
        newer = replace(old, route_id='z', outbound_cost_idr=2_000, retrieved_at='2026-12-26T04:00:00+00:00')
        twin = replace(newer, route_id='y')
        item = assess(replace(offer, routes=(newer, old, twin)))
        self.assertEqual((item.commute.route_id, item.commute.roundtrip_cost_idr), ('y', 3_000))


class AssumptionTests(unittest.TestCase):
    RENT = charge('rent', 1_000_000)

    def test_shared_value_fills_gaps_and_own_value_replaces(self):
        offer = make_offer(self.RENT, charge('electricity', 200_000), charge('water'))
        shared = (assume('charge.amount_idr', 50_000, 'electricity', None),
                  assume('charge.amount_idr', 30_000, 'water', None))
        self.assertEqual(assess(offer, assumptions=shared).recurring_idr, 1_230_000)
        own = assess(offer, assumptions=(*shared, assume('charge.amount_idr', 0, 'electricity')))
        self.assertEqual(own.recurring_idr, 1_030_000)

    def test_shared_value_cannot_undercut_an_observed_minimum(self):
        offer = make_offer(self.RENT, charge('electricity', amount_min_idr=100_000))
        shared = (assume('charge.amount_idr', 50_000, 'electricity', None),)
        self.assertIsNone(assess(offer, assumptions=shared).recurring_idr)

    def test_charge_id_wins_and_an_ambiguous_category_is_an_error(self):
        offer = make_offer(self.RENT, charge('other', charge_id='o1'), charge('other', 10_000, charge_id='o2'))
        named = (assume('charge.amount_idr', 5_000, 'o1'),)
        self.assertEqual(assess(offer, assumptions=named).recurring_idr, 1_015_000)
        with self.assertRaises(ContractError) as caught:
            assess(offer, assumptions=(assume('charge.amount_idr', 5_000, 'other'),))
        self.assertEqual([e.code for e in caught.exception.errors], ['ambiguous_assumption'])

    def test_assumed_deposit_is_cash_with_unknown_refundability(self):
        amount = assume('charge.amount_idr', 500_000, 'deposit')
        item = assess(make_offer(self.RENT), assumptions=(amount,))
        self.assertEqual(item.due_at_signing_idr, 1_500_000)
        self.assertIsNone(item.horizon_total_idr)
        both = assess(make_offer(self.RENT), assumptions=(
            amount, assume('charge.refundable', 'refundable', 'deposit')))
        self.assertEqual((both.horizon_total_idr, both.refundable_deposit_idr), (6_000_000, 500_000))

    def test_terms_can_be_assumed(self):
        offer = make_offer(self.RENT, interval=None, commitment=None)
        self.assertIsNone(assess(offer).due_at_signing_idr)
        item = assess(offer, max_commitment_months=6, assumptions=(
            assume('offer.billing_interval_months', 3), assume('offer.minimum_commitment_months', 6)))
        self.assertEqual((item.status, item.due_at_signing_idr, item.commitment_months), ('eligible', 3_000_000, 6))

    def test_not_applicable_commitment_is_an_answer(self):
        item = assess(make_offer(self.RENT, commitment=months(None, 'not_applicable')), max_commitment_months=1)
        self.assertEqual((item.status, item.beyond_stay_idr), ('eligible', 0))


if __name__ == '__main__':
    unittest.main()
