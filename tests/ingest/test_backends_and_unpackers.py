"""Offline unit tests for blob stores, acquisition backends, source unpackers, and batch collection."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
import io
import json
from pathlib import Path
import tempfile
import unittest

from kost_compass.ingest.connector import Bounds, FetchFailed, Response, StopSource
from kost_compass.ingest.connectors.backends import (
    ApiHttpResponse,
    CustomHttpBackend,
    ExaAcquisitionBackend,
    ParallelAcquisitionBackend,
    ScaleDownAcquisitionBackend,
)
from kost_compass.ingest.connectors.protocol import (
    RegistrySourceCollector,
    collect_and_unpack_batch,
)
from kost_compass.ingest.connectors.unpackers import unpacker_for
from kost_compass.ingest.policy import default_policies
from tests.ingest import pages
from kost_compass.warehouse.blobs import (
    BlobIntegrityError,
    LocalBlobStore,
    S3CompatibleBlobStore,
    bytes_digest,
)

RAW_CAPTURE_COLUMNS = frozenset({
    'capture_id',
    'run_id',
    'source_url',
    'canonical_url',
    'acquisition_provider',
    'acquisition_version',
    'payload_format',
    'is_shadow_benchmark',
    'artifact_role',
    'http_status',
    'fetched_at',
    'fetch_elapsed_ms',
    'acquisition_cost_usd',
    'blob_sha256',
    'blob_uri',
    'unpacker_version',
    'extraction_strategy',
    'has_structured_price_box',
    'has_coordinate_tokens',
    'extracted_json',
    'parse_warnings',
})


class FakeTransport:
    def __init__(self, responses: dict[str, Response | list[Response]]) -> None:
        self.responses = responses
        self.urls: list[str] = []

    def get(self, url: str, *, max_bytes: int) -> Response:
        self.urls.append(url)
        entry = self.responses[url]
        if isinstance(entry, list):
            return entry.pop(0)
        return entry


class FakeS3Error(Exception):
    def __init__(self, code: str, status: int = 404) -> None:
        super().__init__(code)
        self.response = {'Error': {'Code': code}, 'ResponseMetadata': {'HTTPStatusCode': status}}


class FakeS3Client:
    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}
        self.put_calls: int = 0

    def head_object(self, *, Bucket: str, Key: str):
        if (Bucket, Key) not in self.objects:
            raise FakeS3Error('404', 404)
        return {'ContentLength': len(self.objects[(Bucket, Key)])}

    def put_object(self, *, Bucket: str, Key: str, Body: bytes, **kwargs):
        self.put_calls += 1
        self.objects[(Bucket, Key)] = bytes(Body)
        return {'ETag': 'fake'}

    def get_object(self, *, Bucket: str, Key: str):
        if (Bucket, Key) not in self.objects:
            raise FakeS3Error('NoSuchKey', 404)
        return {'Body': io.BytesIO(self.objects[(Bucket, Key)])}


class BlobStoreTests(unittest.TestCase):
    def test_local_blob_store_atomic_write_dedup_and_integrity_check(self) -> None:
        payload = b'<html><body>Kost Blok M Rp 2.250.000</body></html>'
        with tempfile.TemporaryDirectory() as tmpdir:
            store = LocalBlobStore(Path(tmpdir))
            ref1 = store.put_bytes(payload)
            ref2 = store.put_bytes(payload)

            self.assertEqual(ref1, ref2)
            self.assertEqual(ref1.sha256, bytes_digest(payload))
            self.assertEqual(ref1.byte_count, len(payload))
            self.assertTrue(store.exists(ref1.sha256))
            self.assertTrue(store.exists(ref1.sha256[7:]))

            hex_digest = ref1.sha256[7:]
            expected_path = Path(tmpdir) / 'raw' / 'blobs' / f'sha256={hex_digest[:2]}' / f'{hex_digest}.bin'
            self.assertTrue(expected_path.is_file())
            self.assertEqual(list(expected_path.parent.glob('.tmp-*')), [])

            self.assertEqual(store.get_bytes(ref1.sha256), payload)
            self.assertEqual(store.get_bytes(ref1.uri), payload)

            # Corrupt stored blob bytes -> integrity check must fail on read.
            expected_path.write_bytes(b'corrupted-not-gzip')
            with self.assertRaises(BlobIntegrityError):
                store.get_bytes(ref1.sha256)

    def test_local_blob_store_uncompressed_mismatch_raises(self) -> None:
        payload = b'raw payload bytes'
        with tempfile.TemporaryDirectory() as tmpdir:
            store = LocalBlobStore(Path(tmpdir), compress=False)
            ref = store.put_bytes(payload)
            self.assertEqual(store.get_bytes(ref.sha256), payload)

            hex_digest = ref.sha256[7:]
            target = Path(tmpdir) / 'raw' / 'blobs' / f'sha256={hex_digest[:2]}' / f'{hex_digest}.bin'
            target.write_bytes(b'tampered bytes')
            with self.assertRaises(BlobIntegrityError):
                store.get_bytes(ref.sha256)

    def test_s3_compatible_blob_store_with_fake_client(self) -> None:
        fake_client = FakeS3Client()
        store = S3CompatibleBlobStore('kost-private-lake', prefix='prod', client=fake_client)
        payload = b'{"building": "Rukita Kemang"}'

        digest = bytes_digest(payload)
        self.assertFalse(store.exists(digest))

        ref1 = store.put_bytes(payload)
        ref2 = store.put_bytes(payload)

        self.assertEqual(ref1, ref2)
        self.assertEqual(fake_client.put_calls, 1)
        self.assertTrue(ref1.uri.startswith(f's3://kost-private-lake/prod/raw/blobs/sha256={digest[7:9]}/'))
        self.assertTrue(store.exists(digest))
        self.assertEqual(store.get_bytes(ref1.sha256), payload)
        self.assertEqual(store.get_bytes(ref1.uri), payload)

        # Missing blob raises FileNotFoundError
        with self.assertRaises(FileNotFoundError):
            store.get_bytes('sha256:' + '0' * 64)

        # Tampered S3 object fails sha256 verification
        key = ref1.uri.split('s3://kost-private-lake/', 1)[1]
        fake_client.objects[('kost-private-lake', key)] = b'corrupted'
        with self.assertRaises(BlobIntegrityError):
            store.get_bytes(ref1.uri)


class CustomHttpBackendTests(unittest.TestCase):
    def test_fetch_content_success_bounds_delay_and_zero_cost(self) -> None:
        now_t = [10.0]
        sleeps: list[float] = []

        def clock() -> float:
            now_t[0] += 0.05
            return now_t[0]

        def fake_sleep(seconds: float) -> None:
            sleeps.append(seconds)
            now_t[0] += seconds

        url1 = 'https://www.sewakost.com/kost/jakarta/jakarta-selatan/kost-a-101'
        url2 = 'https://www.sewakost.com/kost/jakarta/jakarta-selatan/kost-b-102'
        transport = FakeTransport({
            url1: Response(200, b'<html>ok 1</html>', {'content-type': 'text/html'}),
            url2: Response(200, b'<html>ok 2</html>', {'content-type': 'text/html'}),
        })
        bounds = Bounds(regions=('jakarta-selatan',), max_requests=5, max_bytes=10_000,
                        max_seconds=60.0, min_delay_seconds=10.0)
        backend = CustomHttpBackend(
            allowed_domains=frozenset({'www.sewakost.com'}),
            bounds=bounds,
            transport=transport,
            clock=clock,
            sleep=fake_sleep,
        )

        p1 = backend.fetch_content(url1, max_bytes=5_000)
        p2 = backend.fetch_content(url2, max_bytes=5_000)

        self.assertEqual(p1.payload_format, 'raw_html')
        self.assertEqual(p1.acquisition_provider, 'custom_http')
        self.assertEqual(p1.cost_usd, Decimal('0'))
        self.assertEqual(p1.status, 200)
        self.assertGreaterEqual(p1.elapsed_ms, 0)
        self.assertEqual(p2.body, b'<html>ok 2</html>')
        self.assertEqual(len(sleeps), 1)
        self.assertGreater(sleeps[0], 9.0)

    def test_challenge_and_access_denied_abort_immediately(self) -> None:
        url = 'https://mamikos.com/room/kost-test'
        cases = [
            Response(401, b'unauthorized', {}),
            Response(403, b'forbidden', {}),
            Response(429, b'too many requests', {}),
            Response(451, b'legal block', {}),
            Response(200, b'<html>ok</html>', {'cf-mitigated': 'challenge'}),
            Response(200, b'<div class="cf-challenge">verify</div>', {}),
            Response(200, b'<div class="g-recaptcha"></div>', {}),
            Response(200, b'<div class="h-captcha"></div>', {}),
            Response(200, b'<title>Just a moment...</title>', {}),
        ]
        for resp in cases:
            with self.subTest(status=resp.status, body=resp.body[:25], headers=resp.headers):
                backend = CustomHttpBackend(
                    allowed_domains=frozenset({'mamikos.com'}),
                    bounds=Bounds(regions=('jaksel',), min_delay_seconds=0),
                    transport=FakeTransport({url: resp}),
                    clock=lambda: 0.0,
                    sleep=lambda _: None,
                )
                with self.assertRaises(StopSource) as ctx:
                    backend.fetch_content(url, max_bytes=10_000)
                self.assertEqual(ctx.exception.reason, 'challenge')

    def test_domain_and_redirect_bounds_and_policy_change(self) -> None:
        allowed_url = 'https://mamikos.com/room/a'
        evil_redirect = 'https://evil.example/steal'
        transport = FakeTransport({
            allowed_url: Response(302, b'', {'location': evil_redirect}),
        })
        backend = CustomHttpBackend(
            allowed_domains=frozenset({'mamikos.com'}),
            bounds=Bounds(regions=('jaksel',), min_delay_seconds=0),
            transport=transport,
            clock=lambda: 0.0,
            sleep=lambda _: None,
        )
        with self.assertRaises(StopSource) as ctx:
            backend.fetch_content(allowed_url, max_bytes=10_000)
        self.assertEqual(ctx.exception.reason, 'url_not_allowed')

        # Disallowed domain directly
        with self.assertRaises(StopSource) as ctx2:
            backend.fetch_content('http://mamikos.com/room/a', max_bytes=10_000)
        self.assertEqual(ctx2.exception.reason, 'url_not_allowed')

        # Policy changed mid-run
        policies = [default_policies()['mamikos'], None]
        backend_policy = CustomHttpBackend(
            allowed_domains=frozenset({'mamikos.com'}),
            bounds=Bounds(regions=('jaksel',), min_delay_seconds=0),
            transport=FakeTransport({allowed_url: Response(200, b'ok', {})}),
            source_id='mamikos',
            get_policy=lambda _: policies[0],
            now=datetime(2026, 12, 27, tzinfo=timezone.utc),
            clock=lambda: 0.0,
            sleep=lambda _: None,
        )
        policies[0] = None
        with self.assertRaises(StopSource) as ctx3:
            backend_policy.fetch_content(allowed_url, max_bytes=10_000)
        self.assertEqual(ctx3.exception.reason, 'policy_changed')


class ExternalApiBackendsTests(unittest.TestCase):
    def test_exa_backend_wire_encoding_cost_and_domain_filtering(self) -> None:
        calls: list[tuple[str, dict, dict]] = []
        times = iter([100.0, 100.25, 200.0, 200.40])

        def fake_send(url: str, *, headers: dict, json: dict, timeout: float):
            calls.append((url, headers, json))
            if url.endswith('/search'):
                return ApiHttpResponse(200, json_dumps({
                    'results': [
                        {'url': 'https://www.rukita.co/place/rukita-kemang'},
                        {'url': 'https://evil.example/phish'},
                    ],
                    'nextCursor': 'cur-2',
                }))
            return ApiHttpResponse(200, json_dumps({
                'results': [
                    {
                        'url': 'https://www.rukita.co/place/rukita-kemang',
                        'text': '# Rukita Kemang\nHarga Rp 2.500.000 per bulan',
                    }
                ],
                'costDollars': {'total': 0.0025},
            }))

        backend = ExaAcquisitionBackend(
            api_key='exa-test-key',
            send=fake_send,
            clock=lambda: next(times),
        )
        bounds = Bounds(regions=('jaksel',), max_requests=10, min_delay_seconds=0)
        urls, next_cursor = backend.search_urls(
            'kost kemang jakarta selatan',
            allowed_domains=frozenset({'www.rukita.co', 'rukita.co'}),
            bounds=bounds,
        )
        self.assertEqual(urls, ('https://www.rukita.co/place/rukita-kemang',))
        self.assertEqual(next_cursor, 'cur-2')
        self.assertEqual(calls[0][1]['x-api-key'], 'exa-test-key')
        self.assertEqual(calls[0][2]['includeDomains'], ['rukita.co', 'www.rukita.co'])

        payload = backend.fetch_content('https://www.rukita.co/place/rukita-kemang', max_bytes=50_000)
        self.assertEqual(payload.payload_format, 'provider_markdown')
        self.assertEqual(payload.acquisition_provider, 'exa')
        self.assertEqual(payload.elapsed_ms, 400)
        self.assertEqual(payload.cost_usd, Decimal('0.0025'))
        self.assertIn(b'Rukita Kemang', payload.body)

    def test_parallel_backend_wire_encoding_and_cost_telemetry(self) -> None:
        calls: list[tuple[str, dict]] = []
        times = iter([1.0, 1.15, 2.0, 2.30])

        def fake_send(url: str, *, headers: dict, json: dict, timeout: float):
            calls.append((url, json))
            if url.endswith('/v1beta/search'):
                return ApiHttpResponse(200, json_dumps({
                    'results': [{'url': 'https://cove.id/listings/cove-senopati'}],
                    'next_cursor': None,
                }))
            return ApiHttpResponse(200, json_dumps({
                'results': [{'url': 'https://cove.id/listings/cove-senopati', 'full_content': '# Cove Senopati'}],
                'usage': {'cost_usd': '0.001800'},
            }))

        backend = ParallelAcquisitionBackend(
            api_key='par-test-key',
            send=fake_send,
            clock=lambda: next(times),
        )
        bounds = Bounds(regions=('jaksel',), max_requests=5, min_delay_seconds=0)
        urls, cursor = backend.search_urls(
            'cove senopati',
            allowed_domains=frozenset({'cove.id', 'www.cove.id'}),
            bounds=bounds,
        )
        self.assertEqual(urls, ('https://cove.id/listings/cove-senopati',))
        self.assertIsNone(cursor)
        self.assertEqual(calls[0][1]['source_policy'], {'include_domains': ['cove.id', 'www.cove.id']})

        payload = backend.fetch_content('https://cove.id/listings/cove-senopati', max_bytes=50_000)
        self.assertEqual(payload.payload_format, 'provider_markdown')
        self.assertEqual(payload.acquisition_provider, 'parallel')
        self.assertEqual(payload.elapsed_ms, 300)
        self.assertEqual(payload.cost_usd, Decimal('0.001800'))

    def test_scaledown_backend_provider_json_and_auth_errors(self) -> None:
        times = iter([5.0, 5.12])

        def fake_send(url: str, *, headers: dict, json: dict, timeout: float):
            return ApiHttpResponse(200, json_dumps({
                'url': 'https://cove.id/listings/cove-antasa',
                'http_status': 200,
                'cost_usd': '0.000900',
                'data': {
                    'title': 'Cove Antasa',
                    'latitude': -6.2611,
                    'longitude': 106.8105,
                    'rooms': [{'name': 'Standard', 'base_price': 3_200_000, 'promo_price': 2_900_000}],
                },
            }))

        backend = ScaleDownAcquisitionBackend(
            api_key='sd-key',
            output_format='json',
            send=fake_send,
            clock=lambda: next(times),
        )
        payload = backend.fetch_content('https://cove.id/listings/cove-antasa', max_bytes=50_000)
        self.assertEqual(payload.payload_format, 'provider_json')
        self.assertEqual(payload.acquisition_provider, 'scaledown')
        self.assertEqual(payload.elapsed_ms, 120)
        self.assertEqual(payload.cost_usd, Decimal('0.000900'))

        # Missing API key stops immediately as unauthorized
        no_key = ScaleDownAcquisitionBackend(api_key=None, send=fake_send)
        with self.assertRaises(StopSource) as ctx:
            no_key.fetch_content('https://cove.id/listings/cove-antasa', max_bytes=50_000)
        self.assertEqual(ctx.exception.reason, 'unauthorized')

        # HTTP 429 stops as rate_limited
        throttled = ScaleDownAcquisitionBackend(
            api_key='sd-key',
            send=lambda *a, **kw: ApiHttpResponse(429, '{"error":"rate limit"}'),
        )
        with self.assertRaises(StopSource) as ctx2:
            throttled.fetch_content('https://cove.id/listings/cove-antasa', max_bytes=50_000)
        self.assertEqual(ctx2.exception.reason, 'rate_limited')

        # HTTP 500 raises FetchFailed
        errored = ScaleDownAcquisitionBackend(
            api_key='sd-key',
            send=lambda *a, **kw: ApiHttpResponse(500, 'oops'),
        )
        with self.assertRaises(FetchFailed):
            errored.fetch_content('https://cove.id/listings/cove-antasa', max_bytes=50_000)


class CollectAndUnpackBatchTests(unittest.TestCase):
    def test_end_to_end_infokost_custom_http_and_local_blob_store(self) -> None:
        start_url = 'https://infokost.id/kost/jakarta-selatan'
        detail_url = 'https://infokost.id/listings/kost-blok-m-01'
        list_html = b'<a href="/listings/kost-blok-m-01">Kost</a><a href="/listings/kost-blok-m-01">Foto</a><a href="/blog">Blog</a>'
        detail_html = pages.infokost().encode()

        transport = FakeTransport({
            start_url: Response(200, list_html, {'content-type': 'text/html'}),
            detail_url: Response(200, detail_html, {'content-type': 'text/html'}),
        })
        bounds = Bounds(regions=('jakarta-selatan',), max_pages=1, max_requests=10,
                        max_bytes=500_000, max_seconds=30.0, min_delay_seconds=0.0)
        backend = CustomHttpBackend(
            allowed_domains=frozenset({'infokost.id', 'www.infokost.id'}),
            bounds=bounds,
            transport=transport,
            clock=lambda: 0.0,
            sleep=lambda _: None,
        )
        collector = RegistrySourceCollector('infokost', query_or_seed_url=start_url)
        unpacker = unpacker_for('infokost')

        with tempfile.TemporaryDirectory() as tmpdir:
            blob_store = LocalBlobStore(Path(tmpdir))
            rows = collect_and_unpack_batch(
                collector,
                backend,
                blob_store,
                unpacker,
                bounds,
                run_id='collect-20261227T040000Z-test',
                now_fn=lambda: datetime(2026, 12, 27, 4, 3, 12, tzinfo=timezone.utc),
            )

            self.assertEqual(len(rows), 1)
            row = rows[0]
            self.assertEqual(set(row.keys()), RAW_CAPTURE_COLUMNS)
            self.assertEqual(row['source_url'], detail_url)
            self.assertEqual(row['canonical_url'], detail_url)
            self.assertEqual(row['acquisition_provider'], 'custom_http')
            self.assertEqual(row['payload_format'], 'raw_html')
            self.assertFalse(row['is_shadow_benchmark'])
            self.assertEqual(row['artifact_role'], 'detail_page')
            self.assertEqual(row['http_status'], 200)
            self.assertEqual(row['fetched_at'], '2026-12-27T04:03:12Z')
            self.assertEqual(row['acquisition_cost_usd'], Decimal('0'))
            self.assertTrue(row['has_structured_price_box'])
            self.assertTrue(row['has_coordinate_tokens'])
            self.assertEqual(blob_store.get_bytes(row['blob_sha256']), detail_html)
            self.assertEqual(transport.urls, [start_url, detail_url])

    def test_result_pages_are_followed_up_to_the_bound(self) -> None:
        start = 'https://www.rukita.co/kost/jakarta-selatan'
        listing = '<a href="/place/{}">Kost</a>'.format
        transport = FakeTransport({
            start: Response(200, listing('a').encode()), f'{start}?page=2': Response(200, listing('b').encode()),
            'https://www.rukita.co/place/a': Response(200, pages.rukita().encode()),
            'https://www.rukita.co/place/b': Response(200, b'<html>redesign</html>')})
        bounds = Bounds(regions=('jakarta-selatan',), max_pages=2, max_bytes=500_000, min_delay_seconds=0.0)
        backend = CustomHttpBackend(allowed_domains=frozenset({'www.rukita.co'}), bounds=bounds, transport=transport,
                                    clock=lambda: 0.0, sleep=lambda _: None)
        with tempfile.TemporaryDirectory() as folder:
            rows = collect_and_unpack_batch(RegistrySourceCollector('rukita'), backend, LocalBlobStore(Path(folder)),
                                            unpacker_for('rukita'), bounds, run_id='r')
        self.assertEqual([row['source_url'][-1] for row in rows], ['a'])  # one odd page is skipped, not fatal
        self.assertIn(f'{start}?page=2', transport.urls)

    def _follow(self, *results: Response) -> list[str]:
        """The names found on these results pages, in order; asking for one more page is an error."""
        start = 'https://www.rukita.co/kost/jakarta-selatan'
        answers = {start if n == 1 else f'{start}?page={n}': answer for n, answer in enumerate(results, 1)}
        answers |= {f'https://www.rukita.co/place/{name}': Response(200, pages.rukita().encode()) for name in 'abc'}
        bounds = Bounds(regions=('x',), max_pages=9, max_requests=99, max_bytes=9_000_000, min_delay_seconds=0)
        backend = CustomHttpBackend(allowed_domains=frozenset({'www.rukita.co'}), bounds=bounds, transport=FakeTransport(answers),
                                    clock=lambda: 0.0, sleep=lambda _: None)
        with tempfile.TemporaryDirectory() as folder:
            rows = collect_and_unpack_batch(RegistrySourceCollector('rukita'), backend, LocalBlobStore(Path(folder)),
                                            unpacker_for('rukita'), bounds, run_id='r')
        return [row['source_url'][-1] for row in rows]

    def test_where_a_list_ends(self) -> None:
        a, b, c = (Response(200, f'<a href="/place/{name}">Kost</a>'.encode()) for name in 'abc')
        empty, missing = Response(200, b'<html></html>'), Response(404)
        self.assertEqual(self._follow(a, b, missing), ['a', 'b'])
        self.assertEqual(self._follow(empty, a, empty, b, c, empty, empty), ['a', 'b', 'c'])  # one empty page is not the end
        with self.assertRaisesRegex(FetchFailed, '404'):
            self._follow(missing)
        with self.assertRaisesRegex(FetchFailed, '500'):
            self._follow(a, Response(500))
        for refusal in (403, 429):
            with self.assertRaises(StopSource):
                self._follow(a, Response(refusal))

    def test_a_page_already_collected_is_not_asked_for(self) -> None:
        start = 'https://www.rukita.co/kost/jakarta-selatan'
        old, new = (f'https://www.rukita.co/place/{name}' for name in ('old', 'new'))
        transport = FakeTransport({start: Response(200, f'<a href="{old}">a</a><a href="{new}">b</a>'.encode()), new: Response(200, pages.rukita().encode())})
        bounds = Bounds(regions=('x',), max_pages=1, max_requests=9, max_bytes=9_000_000, min_delay_seconds=0)
        backend = CustomHttpBackend(allowed_domains=frozenset({'www.rukita.co'}), bounds=bounds, transport=transport, clock=lambda: 0.0, sleep=lambda _: None)
        with tempfile.TemporaryDirectory() as folder:
            rows = collect_and_unpack_batch(RegistrySourceCollector('rukita'), backend, LocalBlobStore(Path(folder)), unpacker_for('rukita'), bounds, run_id='r', skip={old})
        self.assertEqual([row['source_url'] for row in rows], [new])
        self.assertEqual(transport.urls, [start, new])

    def test_end_to_end_shadow_benchmark_exa_markdown_flags_lost_signals(self) -> None:
        detail_url = 'https://www.rukita.co/place/rukita-blok-m'
        times = iter([10.0, 10.1, 20.0, 20.3])

        def fake_send(url: str, *, headers: dict, json: dict, timeout: float):
            if url.endswith('/search'):
                return ApiHttpResponse(200, json_dumps({'results': [{'url': detail_url}]}))
            return ApiHttpResponse(200, json_dumps({
                'results': [{'url': detail_url, 'text': '# Rukita Blok M\nMulai Rp 2.300.000/bln'}],
                'costDollars': {'total': 0.0025},
            }))

        backend = ExaAcquisitionBackend(api_key='exa-key', send=fake_send, clock=lambda: next(times))
        blob_store = S3CompatibleBlobStore('kost-private-lake', client=FakeS3Client())
        collector = RegistrySourceCollector('rukita', query_or_seed_url='rukita blok m')
        unpacker = unpacker_for('rukita')
        bounds = Bounds(regions=('jakarta-selatan',), max_pages=1, max_requests=5,
                        max_bytes=500_000, max_seconds=30.0, min_delay_seconds=0.0)

        rows = collect_and_unpack_batch(
            collector,
            backend,
            blob_store,
            unpacker,
            bounds,
            run_id='shadow-exa-001',
            is_shadow_benchmark=True,
            now_fn=lambda: datetime(2026, 12, 27, 5, 0, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(set(row.keys()), RAW_CAPTURE_COLUMNS)
        self.assertTrue(row['is_shadow_benchmark'])
        self.assertEqual(row['acquisition_provider'], 'exa')
        self.assertEqual(row['payload_format'], 'provider_markdown')
        self.assertEqual(row['acquisition_cost_usd'], Decimal('0.0025'))
        self.assertFalse(row['has_structured_price_box'])
        self.assertFalse(row['has_coordinate_tokens'])
        self.assertTrue(blob_store.exists(row['blob_sha256']))


def json_dumps(obj: object) -> str:
    return json.dumps(obj)


if __name__ == '__main__':
    unittest.main()
