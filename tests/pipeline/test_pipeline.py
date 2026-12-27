"""Production pipeline: raw capture -> staging -> clean -> published snapshot."""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from kost_compass.cli import main
from kost_compass.pipeline import (
    DataPaths, RunLedger, clean_run, current_publication, import_raw, parse_run, publish_latest,
    published_listings_path, status_report,
)


def listing_row(row_id: str = 'R1', *, source: str = 'mamikos', title: str = 'Kost Contoh') -> dict:
    return {
        'id': row_id,
        'source': source,
        'url': f'https://example.test/{source}/{row_id}',
        'observed_at': '2026-12-26T09:00:00+00:00',
        'title': title,
        'area': 'Kebayoran Baru',
        'lat': -6.24,
        'lon': 106.80,
        'precision': 'property',
        'box': 'Rp 1.500.000 / bulan',
        'price_idr': 1_500_000,
        'price_period': 'month',
        'price_period_stated': True,
        'from_price': False,
        'promo_idr': None,
        'minimum_months': None,
        'also': [],
        'gender': 'campur',
        'text': 'AC\nWi-Fi\nKamar mandi dalam',
    }


class PipelineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.paths = DataPaths.resolve(self.root / 'data')
        self.paths.ensure()

    def write_rows(self, name: str, rows: list[dict] | list[str]) -> Path:
        path = self.root / name
        lines = [row if isinstance(row, str) else json.dumps(row, ensure_ascii=False) for row in rows]
        path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
        return path

    def run_all(self, source_file: Path, source_id: str = 'mamikos'):
        with RunLedger(self.paths.ledger_path) as ledger:
            raw_run = import_raw(self.paths, ledger, source_file, source_id=source_id)
            parse = parse_run(self.paths, ledger, raw_run.run_id)
            clean = clean_run(self.paths, ledger, parse.run_id)
            pointer = publish_latest(self.paths, ledger, clean_run_id=clean.run_id)
        return raw_run, parse, clean, pointer

    def test_full_pipeline_quarantines_bad_rows_and_publishes(self):
        source = self.write_rows('rows.jsonl', [
            listing_row('R1'),
            listing_row('R1', title='Duplicate ID'),
            '{not json',
            {'id': 'R3'},
            listing_row('R2', source='infokost', title='Kost Kedua'),
        ])
        raw_run, parse, clean, pointer = self.run_all(source)
        self.assertEqual((raw_run.status, parse.status, clean.status), ('succeeded', 'succeeded', 'succeeded'))
        self.assertEqual(parse.counts, {'captures': 1, 'rows': 4, 'parse_errors': 1})
        self.assertEqual(clean.counts['rooms'], 2)
        self.assertEqual(clean.counts['quarantined'], 3)
        version = clean.artifact.rsplit('/', 1)[-1]
        self.assertEqual(pointer['dataset_version'], version)
        self.assertEqual(current_publication(self.paths)['dataset_version'], version)
        published = published_listings_path(self.paths)
        ids = [json.loads(line)['id'] for line in published.read_text(encoding='utf-8').splitlines()]
        self.assertEqual(ids, ['R1', 'R2'])
        offers = (self.paths.published_dataset_dir(version) / 'offers.jsonl').read_text(encoding='utf-8')
        self.assertEqual(len(offers.splitlines()), 2)
        quarantine = [json.loads(line) for line in
                      (self.paths.dataset_dir(version) / 'quarantine.jsonl').read_text(encoding='utf-8').splitlines()]
        self.assertEqual({row['code'] for row in quarantine}, {'invalid_json', 'invalid_row', 'duplicate_id'})

    def test_raw_capture_is_content_addressed_and_manifested(self):
        source = self.write_rows('rows.jsonl', [listing_row('R1')])
        with RunLedger(self.paths.ledger_path) as ledger:
            first = import_raw(self.paths, ledger, source, source_id='mamikos')
            second = import_raw(self.paths, ledger, source, source_id='mamikos')
            self.assertNotEqual(first.run_id, second.run_id)
        blobs = list((self.paths.raw_dir / 'blobs').rglob('*'))
        files = [path for path in blobs if path.is_file()]
        self.assertEqual(len(files), 1)
        manifest = self.paths.run_manifest('mamikos', first.run_id)
        capture = json.loads(manifest.read_text(encoding='utf-8').splitlines()[0])
        self.assertEqual(capture['sha256'], files[0].name)
        self.assertEqual(files[0].read_bytes(), source.read_bytes())

    def test_publish_latest_without_clean_run_fails(self):
        with RunLedger(self.paths.ledger_path) as ledger:
            with self.assertRaises(ValueError):
                publish_latest(self.paths, ledger)
        self.assertIsNone(current_publication(self.paths))

    def test_cli_run_publishes_snapshot_and_app_dataset_serves_it(self):
        source = self.write_rows('rows.jsonl', [listing_row('R1')])
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(main(['pipeline', '--data-root', str(self.paths.root), 'run',
                                   '--file', str(source), '--source', 'mamikos']), 0)
        result = json.loads(output.getvalue().split('\nPublished listings:')[0])
        self.assertEqual(result['publication']['counts']['rooms'], 1)
        self.assertEqual(result['raw_run']['status'], 'succeeded')
        self.assertEqual(result['clean_run']['status'], 'succeeded')
        expected = published_listings_path(self.paths)
        self.assertTrue(expected.is_file())

        calls = []

        def start(host, port, offline, listings):
            calls.append((host, port, offline, listings))

        web = types.ModuleType('kost_compass.web')
        web.start = start
        with mock.patch.dict(sys.modules, {'kost_compass.web': web}), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(['app', '--dataset', str(self.paths.root), '--port', '8765']), 0)
        self.assertEqual(calls, [('127.0.0.1', 8765, False, expected)])

    def test_cli_runs_all_stages_and_reports_status(self):
        source = self.write_rows('rows.jsonl', [listing_row('R1')])
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(main(['pipeline', '--data-root', str(self.paths.root), 'import-raw',
                                   '--file', str(source), '--source', 'mamikos']), 0)
        raw_run = json.loads(output.getvalue().split('\nNext:')[0])['run_id']

        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(main(['pipeline', '--data-root', str(self.paths.root), 'parse',
                                   '--run', raw_run]), 0)
        parse_run_id = json.loads(output.getvalue().split('\nNext:')[0])['run_id']

        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(main(['pipeline', '--data-root', str(self.paths.root), 'clean',
                                   '--run', parse_run_id]), 0)
        clean_output = json.loads(output.getvalue().split('\nNext:')[0])
        clean_run_id = clean_output['run_id']
        version = clean_output['artifact'].rsplit('/', 1)[-1]

        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(main(['pipeline', '--data-root', str(self.paths.root), 'publish',
                                   '--clean-run', clean_run_id]), 0)
        self.assertIn('Published listings:', output.getvalue())

        with RunLedger(self.paths.ledger_path) as ledger:
            status = status_report(self.paths, ledger, limit=10)
        self.assertEqual(status['current']['dataset_version'], version)
        self.assertEqual([run['stage'] for run in status['runs'][:4]],
                         ['publish', 'clean', 'parse', 'import-raw'])
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(main(['pipeline', '--data-root', str(self.paths.root), 'status']), 0)
        self.assertEqual(json.loads(output.getvalue())['current']['dataset_version'], version)
