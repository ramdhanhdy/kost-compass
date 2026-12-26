"""The synthetic replay from manifest to report. All records are invented."""

import contextlib
import csv
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

from kost_compass import cli
from kost_compass.contracts import ContractError, ReplayMissError, file_digest, read_offers
from kost_compass.evaluation import run_manifest
from kost_compass.evaluation.ranking import _legacy, _listing

DEMO = Path(__file__).resolve().parents[1] / 'examples' / 'demo'


class Workspace(unittest.TestCase):
    """A private copy of the demo inputs that a test may change."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.demo = Path(folder.name) / 'demo'
        shutil.copytree(DEMO, self.demo)
        self.path = self.demo / 'replay.json'
        self.tables = {}

        def smaller(manifest):
            manifest.update(bootstrap_resamples=40)
            manifest['protocol'].update(attendance_days=[4, 10, 20])
        self.edit_manifest(smaller)

    def edit_manifest(self, change):
        manifest = json.loads(self.path.read_text(encoding='utf-8'))
        change(manifest)
        self.path.write_text(json.dumps(manifest), encoding='utf-8')

    def edit_rows(self, name, change):
        """Change a JSONL input and record its new digest, so only the content is at fault."""
        file = self.demo / name
        rows = [json.loads(line) for line in file.read_text(encoding='utf-8').splitlines()]
        rows = [row for row in rows if change(row) is not False]
        file.write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')
        self.redigest(name)

    def redigest(self, name):
        def change(manifest):
            for item in manifest['inputs']:
                if item['path'] == name:
                    item['sha256'] = file_digest((self.demo / name).read_bytes())
        self.edit_manifest(change)

    def drop(self, *roles):
        self.edit_manifest(lambda m: m.update(inputs=[i for i in m['inputs'] if i['role'] not in roles]))

    def run_it(self, output_dir=None):
        return run_manifest(self.path, offline=True, output_dir=output_dir)

    def metrics(self):
        return {metric.name: metric for metric in self.run_it().metrics}

    def table(self, name):
        """Rows of one table. The run is kept, so call this only after the last edit of a test."""
        if not self.tables:
            folder = self.demo / 'out'
            for key, path in self.run_it(folder).tables.items():
                with (folder / path).open(encoding='utf-8', newline='') as file:
                    self.tables[key] = list(csv.DictReader(file))
        return self.tables[name]

    def assertCode(self, code):
        with self.assertRaises(ContractError) as caught:
            self.run_it()
        self.assertIn(code, [error.code for error in caught.exception.errors])


class ReplayTests(Workspace):
    def test_replay_is_complete_offline_labeled_and_repeatable(self):
        with mock.patch('socket.socket', side_effect=AssertionError('network used')):
            first = self.run_it(self.demo / 'one')
            second = self.run_it(self.demo / 'two')
        self.assertEqual(first, second)
        self.assertEqual((first.data_kind, first.label), ('synthetic', 'Synthetic replay, not a measured result'))
        self.assertEqual(set(first.charts), {'main_endpoint', 'error_coverage', 'attendance_costs'})
        files = sorted(p.relative_to(self.demo / 'one') for p in (self.demo / 'one').rglob('*') if p.is_file())
        self.assertEqual(len(files), len(first.tables) + len(first.charts) + 1)
        for name in files:
            data = (self.demo / 'one' / name).read_bytes()
            self.assertEqual(data, (self.demo / 'two' / name).read_bytes(), name)
            if name.suffix == '.svg':
                self.assertIn(first.label, data.decode('utf-8'))
            elif name.suffix == '.csv':
                rows = list(csv.reader(io.StringIO(data.decode('utf-8'))))
                self.assertEqual({row[0] for row in rows[1:]}, {'synthetic'}, name)

    def test_recorded_answers_on_invented_texts_are_not_called_simulated(self):
        invented = self.run_it()
        self.edit_manifest(lambda m: m.update(provider_runs='recorded'))
        folder = self.demo / 'out'
        recorded = self.run_it(folder)
        self.assertEqual((recorded.data_kind, recorded.label),
                         ('synthetic', 'Recorded provider answers on invented texts'))
        for chart in recorded.charts.values():
            svg = (folder / chart).read_text(encoding='utf-8')
            self.assertIn(recorded.label, svg)
            self.assertNotIn(invented.label, svg)
        self.assertTrue(any('Every record is invented' in note for note in invented.limitations))
        self.assertFalse(any('Every record is invented' in note for note in recorded.limitations))
        self.assertTrue(any('nothing about real listings or renters' in note for note in recorded.limitations))

    def test_nothing_is_written_without_an_output_folder(self):
        before = sorted(self.demo.rglob('*'))
        report = self.run_it()
        self.assertEqual((report.tables, report.charts), ({}, {}))
        self.assertEqual(sorted(self.demo.rglob('*')), before)

    def test_manifest_with_offers_alone_reports_everything_unavailable(self):
        def only_offers(manifest):
            keep = ('manifest_version', 'manifest_id', 'data_kind', 'seed', 'bootstrap_resamples')
            for key in set(manifest) - {*keep, 'inputs'}:
                del manifest[key]
            manifest['inputs'] = manifest['inputs'][:1]
        self.edit_manifest(only_offers)
        metrics = self.metrics()
        self.assertIn('main_endpoint', metrics)
        self.assertIn('false_affordability', metrics)
        self.assertTrue(all(metric.value is None and metric.unavailable_reason for metric in metrics.values()))

    def test_changed_input_is_refused(self):
        with (self.demo / 'replay' / 'gold.jsonl').open('a', encoding='utf-8') as file:
            file.write('\n')
        self.assertCode('digest_mismatch')

    def test_missing_result_raises_instead_of_calling_a_provider(self):
        self.edit_rows('replay/simulated-a.jsonl', lambda row: row['result']['input_id'] != 'text-D-1')
        with self.assertRaisesRegex(ReplayMissError, 'text-D-1'):
            self.run_it()

    def test_result_for_another_configuration_is_a_miss(self):
        def change(row):
            row['result']['provider']['prompt_version'] = 'later'
        self.edit_rows('replay/simulated-a.jsonl', change)
        with self.assertRaises(ReplayMissError):
            self.run_it()

    def test_leak_between_development_and_test_stops_the_run(self):
        file = self.demo / 'replay' / 'splits.json'
        splits = json.loads(file.read_text(encoding='utf-8'))
        next(item for item in splits['items'] if item['item_id'] == 'text-K-2')['split'] = 'development'
        file.write_text(json.dumps(splits), encoding='utf-8')
        self.redigest('replay/splits.json')
        self.assertCode('split_leakage')

    def test_real_records_in_a_synthetic_run_are_refused(self):
        def first_only(field, value):
            state = {'done': False}

            def change(row):
                if not state['done']:
                    state['done'] = True
                    row.update(data_kind='real', **{field: value})
            return change
        for name, field, value in (('replay/verified.jsonl', 'basis', 'bill'), ('replay/gold.jsonl', 'origin', 'human'),
                                   ('replay/pairs.jsonl', 'origin', 'human')):
            with self.subTest(name):
                self.setUp()
                self.edit_rows(name, first_only(field, value))
                self.assertCode('mixed_data_kinds')

    def test_synthetic_inputs_in_a_real_run_are_refused(self):
        self.edit_manifest(lambda m: m.update(data_kind='real', provider_runs='recorded'))
        self.assertCode('mixed_data_kinds')

    def test_invented_values_cannot_pose_as_human_labels(self):
        self.edit_rows('replay/gold.jsonl', lambda row: row.update(origin='human'))
        self.assertCode('mixed_data_kinds')


class EvidenceScoreTests(Workspace):
    def test_failed_output_counts_against_the_main_endpoint(self):
        before = self.metrics()['main_endpoint.simulated-a']

        def fail(row):
            result = row['result']
            if (result['task'], result['input_id']) == ('extract', 'text-D-1'):
                result.update(status='retryable', claims=[], error={'category': 'timeout', 'message': 'invented'})
        self.edit_rows('replay/simulated-a.jsonl', fail)
        after = self.metrics()['main_endpoint.simulated-a']
        self.assertEqual((after.numerator, after.denominator), (before.numerator - 1, before.denominator))

    def test_right_amount_with_wrong_period_is_wrong(self):
        before = self.metrics()['main_endpoint.simulated-a']

        def yearly(row):
            for claim in row['result']['claims']:
                if row['result']['input_id'] == 'text-D-1' and claim['field'] == 'rent_ordinary':
                    claim['unit'] = 'idr_per_year'
        self.edit_rows('replay/simulated-a.jsonl', yearly)
        self.assertEqual(self.metrics()['main_endpoint.simulated-a'].numerator, before.numerator - 1)

    def test_no_confidence_means_no_confidence_metrics(self):
        def strip(row):
            for item in row['result']['classifications']:
                item.update(confidence=None, probabilities=None)
        self.edit_rows('replay/simulated-a.jsonl', strip)
        metrics = self.metrics()
        for name in ('confident_wrong.simulated-a', 'brier.simulated-a'):
            self.assertIsNone(metrics[name].value)
        self.assertIsNotNone(metrics['brier.simulated-b'].value)

    def test_invented_results_never_report_time_or_cost(self):
        found = [m for name, m in self.metrics().items() if name.startswith(('latency', 'cost_per'))]
        self.assertTrue(found)
        self.assertTrue(all(metric.value is None for metric in found))

    def test_recorded_cost_includes_paid_failures_and_never_guesses(self):
        self.edit_manifest(lambda m: m.update(provider_runs='recorded'))

        def price(row):
            row['result'].update(elapsed_ms=100)
            row['result']['usage'].update(cost='0.001', currency='USD', cost_basis='invented')
        self.edit_rows('replay/simulated-b.jsonl', price)
        metric = self.metrics()['cost_per_1000_valid.simulated-b.extract.local']
        # 24 requests were paid for and 23 were valid.
        self.assertEqual((str(metric.value), metric.denominator), ('1.043478', 23))

        def forget_one(row):
            if row['result']['input_id'] == 'text-D-1':
                row['result']['usage'].update(cost=None)
        self.edit_rows('replay/simulated-b.jsonl', forget_one)
        metric = self.metrics()['cost_per_1000_valid.simulated-b.extract.local']
        self.assertIsNone(metric.value)
        self.assertIn('1 of 24', metric.unavailable_reason)


class DecisionScoreTests(Workspace):
    def setUp(self):
        super().setUp()
        self.edit_manifest(lambda m: m.update(systems=[], provider_runs=None))
        self.drop('cases', 'gold', 'replay', 'pairs')

    def row(self, table, **wanted):
        return next(row for row in self.table(table) if all(row[key] == value for key, value in wanted.items()))

    def test_unknown_cost_is_never_ranked_as_if_it_were_zero(self):
        for days in ('20', '12', '04'):
            scenario = f'replay-office{days}'
            full = self.row('rankings', scenario=scenario, method='commute_aware')
            housing = self.row('rankings', scenario=scenario, method='all_in_cost', variant='as_published')
            for offer in 'CGJ':
                self.assertNotIn(offer, full['order'].split())
                self.assertNotIn(offer, housing['order'].split())
            self.assertEqual(self.row('ablation', scenario=scenario, stage='plus_missing_evidence')
                             ['shown_with_unknown_cost'], '0')
        costs = [row for row in self.table('attendance_costs') if row['offer'] in 'CGJ']
        self.assertEqual({row['recurring_idr'] for row in costs}, {'unavailable'})

    def test_false_affordability_uses_verified_bills_only(self):
        # At 20 days the renter's guess for A gives exactly the budget; the invented bill is higher.
        metric = self.metrics()['false_affordability']
        self.assertEqual((metric.numerator, metric.denominator), (1, 13))

        def forget(row):
            if row['offer_id'] == 'A':
                row['recurring_idr'] = None
        self.edit_rows('replay/verified.jsonl', forget)
        metrics = self.metrics()
        self.assertEqual((metrics['false_affordability'].numerator, metrics['false_affordability'].denominator), (0, 10))
        self.assertEqual(metrics['unverified_recommendations'].numerator, 4)
        # The cheapest feasible bill is no longer known, so no regret is claimed.
        self.assertIsNone(metrics['mean_regret'].value)

    def test_without_verification_only_sensitivity_is_reported(self):
        self.drop('verified')
        report = self.run_it()
        metrics = {metric.name: metric for metric in report.metrics}
        for name in ('false_affordability', 'mean_regret', 'eligibility_correct', 'oracle_constraint_violations'):
            self.assertIsNone(metrics[name].value, name)
        self.assertIsNotNone(metrics['top_choice_changed'].value)
        self.assertTrue(any('sensitivity only' in note for note in report.limitations))

    def test_complete_ledgers_agree_with_the_independent_oracle(self):
        metrics = self.metrics()
        self.assertEqual(metrics['oracle_ledger_equal'].value, 1)
        self.assertEqual(metrics['oracle_constraint_violations'].numerator, 0)
        self.assertGreater(metrics['oracle_constraint_violations'].denominator, 0)

    def test_regret_is_the_verified_gap_to_the_cheapest_feasible_offer(self):
        # Four days: the original order leads to I (Rp2.482.000); A is cheapest at Rp2.250.000.
        row = self.row('rankings', scenario='replay-office04', method='legacy_rank', variant='same_constraints')
        self.assertEqual((row['top'], row['regret_outcome'], row['regret_idr']), ('I', 'scored', '232000'))
        # Unrestricted, it leads to E, which breaks a limit. That is not a regret of some rupiah.
        row = self.row('rankings', scenario='replay-office04', method='legacy_rank', variant='as_published')
        self.assertEqual((row['top'], row['regret_outcome'], row['regret_idr']),
                         ('E', 'infeasible_selection', 'unavailable'))

    def test_attendance_changes_the_leader_at_the_known_crossing(self):
        self.assertEqual(self.row('rankings', scenario='replay-office20', method='commute_aware')['top'], 'B')
        self.assertEqual(self.row('rankings', scenario='replay-office04', method='commute_aware')['top'], 'A')
        self.assertEqual(self.row('attendance_ties', left='A', right='B')['office_days'], '10.0000')

    def test_every_method_and_stage_keeps_the_candidate_set(self):
        self.assertEqual({row['candidates'] for row in self.table('rankings')}, {'12'})
        for row in self.table('rankings'):
            groups = sum(int(row[name]) for name in ('eligible', 'unranked', 'review', 'excluded'))
            self.assertEqual(groups, 12)

    def test_legacy_baseline_is_the_order_of_the_rank_command(self):
        offers = (*read_offers(DEMO / 'offers.jsonl'), *read_offers(DEMO / 'replay' / 'offers.jsonl'))
        listing = self.demo / 'listing.json'
        listing.write_text(json.dumps([_listing(offer) for offer in offers]))
        for budget in (1_900_000, 2_700_000):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                cli.main(['rank', '--input', str(listing), '--target-lat=-6.24', '--target-lon=106.8',
                          '--budget', str(budget)])
            self.assertEqual([row['offer_id'] for row in json.loads(out.getvalue())['rows']],
                             list(_legacy(offers, (-6.24, 106.8), budget).ordered))


if __name__ == '__main__':
    unittest.main()
