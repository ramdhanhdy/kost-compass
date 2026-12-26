"""The compare, demo and evaluate commands. All input data is the invented demo set."""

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

ROOT = Path(__file__).resolve().parents[1]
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

    def test_evaluate_labels_the_replay_and_writes_the_report_only_on_request(self):
        output = self.directory / 'report'
        code, stdout, stderr = invoke('evaluate', '--manifest', DEMO / 'replay.json', '--offline',
                                      '--output-dir', output)
        self.assertEqual(code, 0, stderr)
        report = json.loads((output / 'report.json').read_text(encoding='utf-8'))
        self.assertEqual(stdout.splitlines()[0], report['label'])
        self.assertIn('renter_preference: unavailable', stdout)

    def test_evaluate_rejects_a_changed_input(self):
        (self.directory / 'offers.jsonl').write_text('', encoding='utf-8')
        manifest = json.loads((DEMO / 'replay.json').read_text(encoding='utf-8'))
        manifest['inputs'] = [{'role': 'offers', 'path': 'offers.jsonl', 'sha256': 'sha256:' + '0' * 64}]
        path = self.directory / 'replay.json'
        path.write_text(json.dumps(manifest), encoding='utf-8')
        code, stdout, stderr = invoke('evaluate', '--manifest', path, '--offline')
        self.assertEqual((code, stdout), (2, ''), stderr)
        self.assertIn('offers.jsonl has changed', stderr)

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
