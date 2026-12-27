"""The compare and demo commands. All input data is the invented demo set."""

import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest import mock

from kost_compass.cli import main

ROOT = Path(__file__).resolve().parents[2]
DEMO = ROOT / 'examples' / 'demo'


def invoke(*argv: object) -> tuple[int, str, str]:
    stdout, stderr = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        try:
            code = main([str(arg) for arg in argv])
        except SystemExit as exit_:
            code = exit_.code
    return code, stdout.getvalue(), stderr.getvalue()


class CommandTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)

    def compare(self, offers: Path, scenario: str, output: Path) -> tuple[int, str, str]:
        return invoke('compare', '--input', offers, '--scenario', DEMO / scenario, '--output', output)

    def test_compare_writes_the_reversal_between_twenty_and_four_office_days(self):
        expected = json.loads((DEMO / 'golden-scenario.json').read_text(encoding='utf-8'))
        for wanted, name in zip(expected['expected'], ('office20.json', 'office04.json')):
            with self.subTest(scenario=name):
                output = self.directory / 'new-folder' / name
                code, stdout, stderr = self.compare(DEMO / 'offers.jsonl', name, output)
                self.assertEqual(code, 0, stderr)
                self.assertIn('Simulated data', stdout)
                result = json.loads(output.read_text(encoding='utf-8'))
                self.assertEqual([item['offer_id'] for item in result['eligible']], wanted['eligible_by_cost'])
                self.assertEqual({item['offer_id']: item['recurring_idr'] for item in result['eligible']},
                                 {key: wanted['recurring_idr'][key] for key in wanted['eligible_by_cost']})
                [review] = result['review']
                self.assertIsNone(review['recurring_idr'])
                self.assertEqual(review['budget_threshold_idr'], wanted['c_max_electricity_idr'])

    def test_compare_rejects_bad_or_missing_offers_without_writing_a_result(self):
        broken = self.directory / 'broken.jsonl'
        broken.write_text('{"offer": 1}\n', encoding='utf-8')
        output = self.directory / 'result.json'
        for offers, message in ((broken, 'line[1]'), (self.directory / 'missing.jsonl', 'missing.jsonl')):
            with self.subTest(offers=offers.name):
                code, stdout, stderr = self.compare(offers, 'office20.json', output)
                self.assertEqual((code, stdout), (2, ''), stderr)
                self.assertIn(message, stderr)
                self.assertFalse(output.exists())

    def test_demo_listens_on_loopback_only_and_reports_a_missing_web_extra(self):
        calls = []

        def start(host, port, offline):
            calls.append((host, port, offline))
            raise ImportError('install with pip install -e ".[web]"')

        web = types.ModuleType('kost_compass.web')
        web.start = start
        with mock.patch.dict(sys.modules, {'kost_compass.web': web}):
            code, _, stderr = invoke('demo', '--offline', '--port', '8765')
        self.assertEqual(calls, [('127.0.0.1', 8765, True)])
        self.assertEqual(code, 2)
        self.assertIn('pip install -e ".[web]"', stderr)


if __name__ == '__main__':
    unittest.main()
