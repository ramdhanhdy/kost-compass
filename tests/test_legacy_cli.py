"""Pin the `rank` command as it behaved before Release A. All records are invented."""

import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from kost_compass.cli import main

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).parent / 'fixtures' / 'legacy'
TARGET = ['--target-lat', '0', '--target-lon', '0', '--budget', '2400000']


def saved_output(name: str) -> bytes:
    text = (FIXTURES / name).read_bytes().replace(b'\r\n', b'\n')
    return text.replace(b'\n', os.linesep.encode())


def run_cli(*args: str) -> subprocess.CompletedProcess:
    env = {**os.environ, 'PYTHONUTF8': '1', 'COLUMNS': '80'}
    env.pop('PYTHONIOENCODING', None)
    return subprocess.run([sys.executable, '-m', 'kost_compass', *args],
                          cwd=ROOT, env=env, capture_output=True)


class SavedOutputTests(unittest.TestCase):
    def test_baseline_rank_command_is_byte_identical(self):
        result = run_cli('rank', '--input', 'examples/schema-only.json',
                         '--target-lat=-6.2374409', '--target-lon=106.798634',
                         '--budget', '2400000', '--max-distance', '3')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, b'')
        self.assertEqual(result.stdout, saved_output('rank.stdout.txt'))

    def test_rank_help_is_unchanged(self):
        result = run_cli('rank', '--help')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, saved_output('rank-help.txt'))

    def test_top_level_help_still_offers_rank(self):
        # Other commands may be added, so the full top-level text is not pinned.
        result = run_cli('--help')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b'Calculate exact monthly budget flags', result.stdout)


class RankInputTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)

    def rank(self, content: str, *extra: str) -> tuple[int, str, str]:
        path = self.directory / 'records.json'
        path.write_text(content, encoding='ascii')
        return self.invoke(['rank', '--input', str(path), *TARGET, *extra])

    def invoke(self, argv: list[str]) -> tuple[int, str, str]:
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            try:
                code = main(argv)
            except SystemExit as exit_:
                code = exit_.code
        return code, stdout.getvalue(), stderr.getvalue()

    def assert_rejected(self, outcome: tuple[int, str, str], message: str = ''):
        code, stdout, stderr = outcome
        self.assertEqual(code, 2, stderr)
        self.assertEqual(stdout, '')
        self.assertIn(f'kost-compass: error: {message}', stderr)

    def test_unparseable_json_is_rejected(self):
        for content in ['', '[{', "[{'price_idr': 1}]", '[] []']:
            with self.subTest(content=content):
                self.assert_rejected(self.rank(content))

    def test_wrong_top_level_shape_is_rejected(self):
        for content in ['{}', 'null', '"rows"', '[1]', '[{}, null]', '[[]]']:
            with self.subTest(content=content):
                self.assert_rejected(self.rank(content), 'Input must be a JSON array of listing objects')

    def test_unreadable_input_path_is_rejected(self):
        for path in [self.directory / 'missing.json', self.directory]:
            with self.subTest(path=path):
                self.assert_rejected(self.invoke(['rank', '--input', str(path), *TARGET]))

    def test_nonfinite_number_in_any_field_produces_no_partial_output(self):
        for content in ['[{"note": NaN}]', '[{}, {"note": Infinity}]', '[{"price_idr": -Infinity}]']:
            with self.subTest(content=content):
                self.assert_rejected(self.rank(content))

    def test_swapped_or_non_numeric_listing_coordinates_are_rejected(self):
        for latitude, longitude in [(106.798634, -6.2374409), ('-6.2', 106.8), (-6.2, '106.8'),
                                    (True, 106.8)]:
            with self.subTest(latitude=latitude, longitude=longitude):
                content = json.dumps([{}, {'latitude': latitude, 'longitude': longitude}])
                self.assert_rejected(self.rank(content), 'Coordinates must be finite numeric degrees')

    def test_swapped_target_coordinates_are_rejected(self):
        path = self.directory / 'records.json'
        path.write_text('[]', encoding='ascii')
        outcome = self.invoke(['rank', '--input', str(path), '--target-lat', '106.798634',
                               '--target-lon', '-6.2374409', '--budget', '1'])
        self.assert_rejected(outcome, 'Coordinates must be finite numeric degrees')

    def test_non_integer_budget_is_rejected(self):
        for budget in ['2400000.0', '2.4jt', '2.400.000', '']:
            with self.subTest(budget=budget):
                code, stdout, stderr = self.rank('[]', f'--budget={budget}')
                self.assertEqual((code, stdout), (2, ''))
                self.assertIn('kost-compass rank: error: argument --budget: invalid int value', stderr)

    def test_every_constraint_argument_except_radius_is_required(self):
        full = ['--input', 'unused.json', *TARGET]
        for index in range(0, len(full), 2):
            with self.subTest(missing=full[index]):
                code, stdout, stderr = self.invoke(['rank', *full[:index], *full[index + 2:]])
                self.assertEqual((code, stdout), (2, ''))
                self.assertIn(f'the following arguments are required: {full[index]}', stderr)

    def test_orders_by_budget_bucket_then_distance_and_keeps_ties_in_input_order(self):
        def row(name, price, longitude=None):
            return {'name': name, 'price_idr': price, 'price_period': 'month',
                    'latitude': None if longitude is None else 0, 'longitude': longitude}

        rows = [row('over-near', 3000000, 0.001), row('unknown-no-point', None),
                row('within-no-point', 1000000), row('unknown-far', None, 0.5),
                row('within-far', 2400000, 0.2), row('within-tie-1', 2000000, 0.1),
                row('within-tie-2', 1, 0.1)]
        code, stdout, stderr = self.rank(json.dumps(rows))
        self.assertEqual(code, 0, stderr)
        output = json.loads(stdout)
        self.assertEqual(output['count'], 7)
        self.assertEqual(output['target'], [0.0, 0.0])
        self.assertEqual([item['name'] for item in output['rows']],
                         ['within-tie-1', 'within-tie-2', 'within-far', 'within-no-point',
                          'unknown-far', 'unknown-no-point', 'over-near'])


if __name__ == '__main__':
    unittest.main()
