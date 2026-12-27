"""Concrete connectors: HTTP transport, HTML extraction and collect -> raw -> clean flow."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import tempfile
import unittest
from pathlib import Path

from kost_compass.ingest.connector import Bounds, Response, run_connector
from kost_compass.ingest.connectors import (
    RequestsTransport, SOURCE_CONFIGS, adapter_for, parse_html_capture, parse_html_listing,
)
from kost_compass.ingest.listings import bundle_from_row
from kost_compass.ingest.policy import default_policies
from kost_compass.pipeline import (
    DataPaths, RunLedger, clean_run, collect_source, current_publication, parse_run, publish_latest,
)
from kost_compass.pipeline.raw import read_manifest

LIST_URL = SOURCE_CONFIGS['infokost'].start_url
DETAIL_URL = 'https://infokost.id/listings/demo-kost-1'
LIST_HTML = ('<html><body><a href="/listings/demo-kost-1">Demo</a>'
             '<a href="/kost/jakarta-selatan">Other</a></body></html>').encode()
DETAIL_HTML = b'''<html><head>
<title>Kost Contoh | Infokost</title>
<meta property="og:title" content="Kost Contoh">
<meta name="description" content="Kamar di Kebayoran Baru mulai Rp 1.500.000/bulan">
</head><body><p>AC, Wi-Fi, Kamar Mandi Dalam</p>
<div>Latitude: -6.2345 Longitude: 106.8123</div></body></html>'''


class FakeSession:
    def __init__(self) -> None:
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        response = FakeResponse()
        return response


class FakeResponse:
    status_code = 200
    headers = {'Content-Type': 'text/html', 'X-Test': '1'}

    def iter_content(self, chunk_size):
        yield b'<html>'
        yield b'ok</html>'

    def close(self):
        pass


class FakeTransport:
    def __init__(self, responses):
        self.responses = responses
        self.urls = []

    def get(self, url, *, max_bytes):
        self.urls.append(url)
        return self.responses[url]


def html_response(body: bytes) -> Response:
    return Response(200, body, {'content-type': 'text/html; charset=utf-8'})


class ConnectorTests(unittest.TestCase):
    def test_requests_transport_never_follows_redirects(self):
        session = FakeSession()
        transport = RequestsTransport(session=session)
        response = transport.get('https://example.test/', max_bytes=100)
        self.assertEqual(response.status, 200)
        self.assertEqual(response.body, b'<html>ok</html>')
        self.assertEqual(session.calls[0][1]['allow_redirects'], False)
        self.assertEqual(session.calls[0][1]['timeout'], 20.0)

    def test_html_listing_parser_produces_cleanable_row(self):
        row = parse_html_listing(DETAIL_HTML, SOURCE_CONFIGS['infokost'], url=DETAIL_URL)
        self.assertIsNotNone(row)
        assert row is not None
        self.assertEqual(row['source'], 'infokost')
        self.assertEqual(row['url'], DETAIL_URL)
        self.assertEqual(row['price_idr'], 1_500_000)
        self.assertEqual(row['price_period'], 'month')
        self.assertTrue(row['price_period_stated'])
        self.assertEqual(row['area'], 'Kebayoran Baru')
        self.assertEqual((row['lat'], row['lon']), (-6.2345, 106.8123))
        self.assertEqual(row['precision'], 'property')
        bundle = bundle_from_row(row)
        self.assertEqual(bundle.offer_id, row['id'])
        self.assertIsNotNone(bundle.location)

    def test_configured_connector_discovers_and_parses_detail(self):
        transport = FakeTransport({LIST_URL: html_response(LIST_HTML),
                                   DETAIL_URL: html_response(DETAIL_HTML)})
        connector = adapter_for('infokost')
        policy = default_policies()['infokost']
        report = run_connector(
            connector, transport, Bounds(regions=('jakarta-selatan',), max_pages=1, max_requests=10,
                                         max_bytes=1_000_000, max_seconds=30, min_delay_seconds=0),
            get_policy=lambda _: policy,
            now=datetime(2026, 12, 27, tzinfo=timezone.utc),
            clock=lambda: 0.0, sleep=lambda _: None,
        )
        self.assertEqual(report.status, 'complete')
        self.assertEqual(report.counts['valid'], 1)
        self.assertEqual(report.records[0]['url'], DETAIL_URL)
        self.assertEqual(transport.urls, [LIST_URL, DETAIL_URL])

    def test_collect_captures_raw_then_parse_clean_publish(self):
        with tempfile.TemporaryDirectory() as directory:
            paths = DataPaths.resolve(Path(directory) / 'data')
            paths.ensure()
            transport = FakeTransport({LIST_URL: html_response(LIST_HTML),
                                       DETAIL_URL: html_response(DETAIL_HTML)})
            with RunLedger(paths.ledger_path) as ledger:
                run = collect_source(
                    paths, ledger, source_id='infokost', transport=transport,
                    bounds=Bounds(regions=('jakarta-selatan',), max_pages=1, max_requests=10,
                                  max_bytes=1_000_000, max_seconds=30, min_delay_seconds=0),
                )
                self.assertEqual(run.status, 'succeeded')
                self.assertEqual(run.counts['captures'], 2)
                captures = read_manifest(paths, 'infokost', run.run_id)
                self.assertEqual([capture.url for capture in captures], [LIST_URL, DETAIL_URL])

                parsed = parse_run(paths, ledger, run.run_id)
                self.assertEqual(parsed.counts['rows'], 1)
                cleaned = clean_run(paths, ledger, parsed.run_id)
                self.assertEqual(cleaned.counts['rooms'], 1)
                pointer = publish_latest(paths, ledger, clean_run_id=cleaned.run_id)
                self.assertEqual(pointer['counts']['rooms'], 1)
                self.assertEqual(current_publication(paths)['dataset_version'], pointer['dataset_version'])
                published = paths.published_dataset_dir(pointer['dataset_version']) / 'listings.jsonl'
                rows = [json.loads(line) for line in published.read_text(encoding='utf-8').splitlines()]
                self.assertEqual([row['source'] for row in rows], ['infokost'])

    def test_non_detail_capture_is_ignored(self):
        self.assertIsNone(parse_html_capture('infokost', LIST_URL, '2026-12-27T00:00:00Z', LIST_HTML))


if __name__ == '__main__':
    unittest.main()
