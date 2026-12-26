"""Metric arithmetic and split checks. All records are invented."""

from collections import Counter
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
import unittest

from kost_compass.contracts import ContractError, read_offers
from kost_compass.evaluation.evidence import slot_outcome
from kost_compass.evaluation.metrics import (
    Bootstrap, macro_f1, mcnemar_exact, paired_difference, percentile, pooled, share, tally,
)
from kost_compass.evaluation.records import SplitManifest
from kost_compass.evaluation.splits import check_splits

DEMO = Path(__file__).resolve().parents[1] / 'examples' / 'demo'


class MetricTests(unittest.TestCase):
    def test_zero_denominator_is_unavailable(self):
        for groups in ({}, {'g1': (0, 0)}):
            metric = share('false_affordability', groups, Bootstrap(1, 100), 'No verified costs')
            self.assertIsNone(metric.value)
            self.assertIsNone(metric.ci_low)
            self.assertEqual((metric.denominator, metric.unavailable_reason), (0, 'No verified costs'))

    def test_share_counts_records_and_groups_apart(self):
        records = [('g1', True), ('g1', True), ('g1', False), ('g2', False)]
        metric = share('x', tally(records), Bootstrap(1, 100), '')
        self.assertEqual((metric.value, metric.numerator, metric.denominator, metric.groups),
                         (Decimal('0.5'), 2, 4, 2))

    def test_bootstrap_resamples_whole_groups(self):
        # Two groups that disagree completely: only 0, 1/2 and 1 can occur. Resampling
        # the 200 records one by one would give a narrow interval around one half.
        groups = [(100, 100), (0, 100)]
        self.assertEqual(Bootstrap(7, 2000).interval('x', groups, pooled), (0, 1))

    def test_bootstrap_repeats_for_a_seed_and_needs_two_groups(self):
        groups = [(i % 3, 3) for i in range(12)]
        first = Bootstrap(7, 500).interval('x', groups, pooled)
        self.assertEqual(first, Bootstrap(7, 500).interval('x', groups, pooled))
        self.assertLess(first[0], first[1])
        self.assertIsNone(Bootstrap(7, 500).interval('x', groups[:1], pooled))

    def test_no_interval_when_resamples_are_often_undefined(self):
        self.assertIsNone(Bootstrap(7, 500).interval('x', [(1, 1), (0, 0), (0, 0)], pooled))

    def test_macro_f1_by_hand(self):
        # included: F1 = 2*2/(2*2+1+0) = 4/5; separate: 2*1/(2*1+0+2) = 1/2.
        confusion = Counter({('included', 'included'): 2, ('separate', 'separate'): 1,
                             ('separate', 'included'): 1, ('separate', 'no_answer'): 1})
        self.assertEqual(macro_f1([confusion]), Fraction(13, 20))
        self.assertIsNone(macro_f1([]))

    def test_paired_statistics_by_hand(self):
        self.assertEqual(paired_difference([(1, 0, 1), (1, 1, 1), (0, 1, 2)]), 0)
        self.assertEqual(mcnemar_exact(5, 0), Fraction(1, 16))
        self.assertEqual(mcnemar_exact(2, 2), 1)
        self.assertIsNone(mcnemar_exact(0, 0))

    def test_percentile_is_an_observed_value(self):
        self.assertEqual(percentile([40, 10, 30, 20], 50), 20)
        self.assertEqual(percentile([40, 10, 30, 20], 95), 40)

    def test_field_outcomes_keep_missing_and_wrong_apart(self):
        fact, other, none = frozenset({1}), frozenset({2}), frozenset()
        cases = [(fact, fact, True, 'exact'), (fact, other, True, 'wrong_value'), (fact, none, True, 'omission'),
                 (none, other, True, 'false_assertion'), (none, none, True, 'correctly_missing'),
                 (none, none, False, 'no_answer')]
        for expected, claimed, answered, outcome in cases:
            with self.subTest(outcome=outcome):
                self.assertEqual(slot_outcome(expected, claimed, answered), outcome)


class SplitTests(unittest.TestCase):
    def check(self, items, *, links=(), texts=None, offers=()):
        manifest = SplitManifest.from_dict({
            'split_version': '1', 'data_kind': 'synthetic', 'frozen_at': '2026-12-26T00:00:00+00:00',
            'grouping_rule': 'property', 'links': [
                {'left_item_id': a, 'right_item_id': b, 'reason': 'repost'} for a, b in links],
            'items': [{'item_id': item, 'group_id': group, 'property_id': place, 'split': split,
                       'source_id': 'synthetic'} for item, group, place, split in items]})
        return check_splits(manifest, texts or {}, offers)

    def assertCode(self, code, items, **kwargs):
        with self.assertRaises(ContractError) as caught:
            self.check(items, **kwargs)
        self.assertIn(code, [error.code for error in caught.exception.errors])

    def test_clean_splits_pass(self):
        index = self.check([('t1', 'g1', 'p1', 'test'), ('t2', 'g1', 'p1', 'test'), ('t3', 'g2', None, 'development')])
        self.assertEqual(index.group('t2'), 'g1')

    def test_every_kind_of_leakage_is_refused(self):
        apart = [('t1', 'g1', 'p1', 'test'), ('t2', 'g2', 'p2', 'development'), ('t3', 'g3', 'p3', 'test')]
        cases = {
            'same group': ([('t1', 'g1', None, 'test'), ('t2', 'g1', None, 'development')], {}),
            'same property': ([('t1', 'g1', 'p1', 'test'), ('t2', 'g2', 'p1', 'challenge')], {}),
            'pilot counts too': ([('t1', 'g1', 'p1', 'test'), ('t2', 'g2', 'p1', 'pilot')], {}),
            'declared link': (apart, {'links': [('t1', 't2')]}),
            'chain of links': (apart, {'links': [('t1', 't3'), ('t3', 't2')]}),
            'same text after cosmetic edits': (apart, {'texts': {'t1': 'Sewa 1,8 jt/bln. KM dalam!',
                                                                't2': 'SEWA 1,8 jt / bln\nkm dalam'}}),
        }
        for name, (items, extra) in cases.items():
            with self.subTest(name):
                self.assertCode('split_leakage', items, **extra)

    def test_offer_property_and_text_are_checked_not_just_the_declared_ones(self):
        offer = read_offers(DEMO / 'offers.jsonl')[0]
        self.assertCode('split_leakage', [('A', 'g1', None, 'test'), ('t2', 'g2', 'prop-A', 'development')],
                        offers=[offer])
        self.assertCode('split_leakage', [('A', 'g1', None, 'test'), ('t2', 'g2', None, 'development')],
                        offers=[offer], texts={'t2': offer.texts[0].text.upper()})

    def test_related_items_in_two_groups_are_refused(self):
        self.assertCode('group_mismatch', [('t1', 'g1', 'p1', 'test'), ('t2', 'g2', 'p1', 'test')])

    def test_unassigned_and_repeated_items_are_refused(self):
        self.assertCode('unassigned_item', [('t1', 'g1', None, 'test')], texts={'t9': 'teks'})
        self.assertCode('duplicate_id', [('t1', 'g1', None, 'test'), ('t1', 'g1', None, 'test')])


if __name__ == '__main__':
    unittest.main()
