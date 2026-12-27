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
from kost_compass.ingest.connectors.unpackers import (
    HydrationJsonUnpacker,
    InfokostCollector,
    JsonLdDomUnpacker,
    PinhomeCollector,
    ScopedDomUnpacker,
    extract_infokost_primary_links,
    filter_pinhome_rental_urls,
    unpacker_for,
)
from kost_compass.ingest.policy import default_policies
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
            Response(200, b'<script src="/cdn-cgi/challenge-platform/h/g"></script>', {}),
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


class UnpackerDispatchAndHydrationTests(unittest.TestCase):
    def test_unpacker_for_dispatches_by_registry_strategy(self) -> None:
        self.assertIsInstance(unpacker_for('mamikos'), HydrationJsonUnpacker)
        self.assertIsInstance(unpacker_for('rukita'), HydrationJsonUnpacker)
        self.assertIsInstance(unpacker_for('cove'), HydrationJsonUnpacker)
        self.assertIsInstance(unpacker_for('pinhome'), JsonLdDomUnpacker)
        self.assertIsInstance(unpacker_for('infokost'), JsonLdDomUnpacker)
        self.assertIsInstance(unpacker_for('sewakost'), ScopedDomUnpacker)
        with self.assertRaises(ValueError):
            unpacker_for('nonexistent_source')

    def test_hydration_unpacker_rukita_next_data_multi_room_and_pii_redaction(self) -> None:
        next_data = {
            'props': {
                'pageProps': {
                    'building': {
                        'name': 'Rukita Kemang Timur',
                        'latitude': -6.2654,
                        'longitude': 106.8199,
                        'description': 'Dekat MRT, hubungi Pak Budi 0812-3456-7890 atau wa.me/6281234567890',
                        'rooms': [
                            {'id': 'rm-1', 'name': 'Pocket Single', 'base_price': 2400000, 'promo_price': 2100000},
                            {'id': 'rm-2', 'name': 'Regular Queen', 'base_price': 3100000, 'promo_price': 2800000},
                        ],
                    }
                }
            }
        }
        html = (
            '<html><head>'
            '<title>Rukita Kemang Timur</title>'
            '<link rel="canonical" href="https://www.rukita.co/place/rukita-kemang-timur">'
            f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(next_data)}</script>'
            '</head><body><div id="__next">Loading...</div></body></html>'
        ).encode('utf-8')

        unpacker = unpacker_for('rukita')
        result = unpacker.unpack(html, url='https://www.rukita.co/place/rukita-kemang-timur')

        self.assertEqual(result.extraction_strategy, 'hydration_json')
        self.assertTrue(result.has_structured_price_box)
        self.assertTrue(result.has_coordinate_tokens)
        self.assertEqual(len(result.extracted_json['rooms']), 2)
        self.assertEqual(result.extracted_json['dom_blocks']['price_box_raw'], '2400000')
        self.assertEqual(result.extracted_json['dom_blocks']['promo_box_raw'], '2100000')
        self.assertEqual(
            result.extracted_json['dom_blocks']['map_pin_raw'],
            {'lat_token': '-6.2654', 'lon_token': '106.8199'},
        )
        desc = result.extracted_json['dom_blocks']['description_raw']
        self.assertNotIn('0812-3456-7890', desc)
        self.assertNotIn('wa.me/', desc)
        self.assertIn('[TELEPON]', desc)
        # Hydration object itself also has redacted description while keeping coordinates intact
        hyd_building = result.extracted_json['hydration']['props']['pageProps']['building']
        self.assertNotIn('0812-3456-7890', hyd_building['description'])
        self.assertEqual(hyd_building['latitude'], -6.2654)

    def test_hydration_unpacker_mamikos_window_nuxt_extraction(self) -> None:
        nuxt_payload = {
            'room': {
                'title': 'Kost Melati Kebayoran',
                'price_title_format': 'Rp 2.250.000 / bulan',
                'promo_price_format': 'Rp 1.950.000 bulan pertama',
                'location': {'lat': -6.23812, 'lng': 106.80144},
                'description': 'Full furnished, kontak 081398765432',
            }
        }
        html = (
            '<html><head><title>Kost Melati</title></head><body>'
            f'<script>window.__NUXT__ = {json.dumps(nuxt_payload)};</script>'
            '<div class="skeleton">Loading cards...</div>'
            '</body></html>'
        ).encode('utf-8')

        result = unpacker_for('mamikos').unpack(html, url='https://mamikos.com/room/kost-melati')
        self.assertTrue(result.has_structured_price_box)
        self.assertTrue(result.has_coordinate_tokens)
        self.assertEqual(result.extracted_json['dom_blocks']['price_box_raw'], 'Rp 2.250.000 / bulan')
        self.assertEqual(result.extracted_json['dom_blocks']['promo_box_raw'], 'Rp 1.950.000 bulan pertama')
        self.assertEqual(
            result.extracted_json['dom_blocks']['map_pin_raw'],
            {'lat_token': '-6.23812', 'lon_token': '106.80144'},
        )
        self.assertNotIn('081398765432', result.extracted_json['dom_blocks']['description_raw'])

    def test_hydration_unpacker_cove_provider_json_multi_room(self) -> None:
        provider_payload = json.dumps({
            'title': 'Cove Antasa',
            'canonical_url': 'https://cove.id/listings/cove-antasa',
            'latitude': -6.2611,
            'longitude': 106.8105,
            'description': 'Available from Jan 2027. Contact 0812-3333-4444.',
            'rooms': [
                {'name': 'Deluxe', 'base_price': 3400000, 'promo_price': 3100000, 'available_from': '2027-01-05'},
            ],
        }).encode('utf-8')
        result = unpacker_for('cove').unpack(
            provider_payload,
            url='https://cove.id/listings/cove-antasa',
            payload_format='provider_json',
        )
        self.assertEqual(result.extraction_strategy, 'provider_structured')
        self.assertTrue(result.has_structured_price_box)
        self.assertTrue(result.has_coordinate_tokens)
        self.assertEqual(len(result.extracted_json['rooms']), 1)
        self.assertEqual(result.extracted_json['dom_blocks']['price_box_raw'], '3400000')
        self.assertEqual(result.extracted_json['dom_blocks']['promo_box_raw'], '3100000')
        self.assertNotIn('0812-3333-4444', result.extracted_json['dom_blocks']['description_raw'])

    def test_hydration_unpacker_detects_markdown_coordinate_and_price_box_loss(self) -> None:
        markdown = (
            '# Rukita Kemang Timur\n\n'
            'Harga mulai Rp 2.400.000 per bulan di Kemang. Hubungi 0812-0000-1111.\n'
        ).encode('utf-8')

        result = unpacker_for('rukita').unpack(
            markdown,
            url='https://www.rukita.co/place/rukita-kemang-timur',
            payload_format='provider_markdown',
        )
        self.assertFalse(result.has_structured_price_box)
        self.assertFalse(result.has_coordinate_tokens)
        self.assertIsNone(result.extracted_json['hydration'])
        self.assertIn('markdown_stripped_hydration_scripts', result.parse_warnings)
        self.assertNotIn('0812-0000-1111', result.extracted_json['dom_blocks']['description_raw'])


class JsonLdAndCollectorsTests(unittest.TestCase):
    def test_pinhome_preserves_malformed_coordinates_verbatim_and_annual_offers(self) -> None:
        ld_json = {
            '@context': 'https://schema.org',
            '@type': 'Apartment',
            'name': 'Kost Senopati Residence',
            'description': 'Min sewa 3 bulan. Hubungi cs@example.com atau 081122334455',
            'geo': {
                '@type': 'GeoCoordinates',
                'latitude': '-6.245.12',
                'longitude': '106,80144',
            },
            'offers': [
                {'@type': 'Offer', 'price': 2500000, 'priceCurrency': 'IDR', 'name': 'Bulanan'},
                {'@type': 'Offer', 'price': 27000000, 'priceCurrency': 'IDR', 'name': 'Tahunan'},
            ],
        }
        html = (
            '<html><head>'
            '<title>Kost Senopati | Pinhome</title>'
            f'<script type="application/ld+json">{json.dumps(ld_json)}</script>'
            '</head><body>'
            '<div class="price-box">Rp 2.500.000 / bulan</div>'
            '<dl><dt>Min. Sewa</dt><dd>3 Bulan</dd><dt>Tipe</dt><dd>Putri</dd></dl>'
            '</body></html>'
        ).encode('utf-8')

        result = unpacker_for('pinhome').unpack(html, url='https://www.pinhome.id/kost/kamar/senopati-1')
        self.assertTrue(result.has_structured_price_box)
        self.assertTrue(result.has_coordinate_tokens)
        # Exact malformed tokens MUST be preserved verbatim (not auto-repaired!)
        self.assertEqual(
            result.extracted_json['dom_blocks']['map_pin_raw'],
            {'lat_token': '-6.245.12', 'lon_token': '106,80144'},
        )
        self.assertIn('malformed_coordinate_token', result.parse_warnings)
        self.assertEqual(len(result.extracted_json['json_ld'][0]['offers']), 2)
        self.assertEqual(
            result.extracted_json['dom_blocks']['spec_items'],
            [{'label': 'Min. Sewa', 'value': '3 Bulan'}, {'label': 'Tipe', 'value': 'Putri'}],
        )
        self.assertNotIn('081122334455', result.extracted_json['dom_blocks']['description_raw'])
        self.assertNotIn('cs@example.com', result.extracted_json['dom_blocks']['description_raw'])

    def test_infokost_collector_excludes_recommended_carousel_and_footer(self) -> None:
        list_html = b'''<html><body>
          <div id="search-results" class="listing-results">
            <a href="/listings/primary-kost-1">Kost Primary 1</a>
            <a href="/listings/primary-kost-2">Kost Primary 2</a>
            <div class="recommended-carousel">
              <a href="/listings/carousel-noise-99">Rekomendasi Kost</a>
            </div>
          </div>
          <section class="nearby-kost-slider">
            <a href="/listings/nearby-noise-88">Kost Terdekat</a>
          </section>
          <footer>
            <a href="/listings/footer-noise-77">Footer Kost</a>
          </footer>
        </body></html>'''

        links = extract_infokost_primary_links(list_html, 'https://infokost.id/kost/jakarta-selatan')
        self.assertEqual(
            links,
            (
                'https://infokost.id/listings/primary-kost-1',
                'https://infokost.id/listings/primary-kost-2',
            ),
        )

    def test_pinhome_collector_filters_out_non_rental_sales_routes(self) -> None:
        raw_urls = [
            'https://www.pinhome.id/kost/kamar/kamar-putri-blok-m-123',
            'https://www.pinhome.id/dijual/rumah-mewah-kebayoran-999',
            'https://www.pinhome.id/kost-dijual/gedung-kost-20-kamar-456',
            'https://www.pinhome.id/properti-dijual/apartemen-senopati-789',
            'https://www.pinhome.id/kost/kamar/kamar-putra-setiabudi-456',
        ]
        filtered = filter_pinhome_rental_urls(raw_urls)
        self.assertEqual(
            filtered,
            (
                'https://www.pinhome.id/kost/kamar/kamar-putri-blok-m-123',
                'https://www.pinhome.id/kost/kamar/kamar-putra-setiabudi-456',
            ),
        )

        # Also verify PinhomeCollector.discover uses the filter
        class StubBackend:
            provider_id = 'exa'
            version = 'exa-1'

            def search_urls(self, query, *, allowed_domains, bounds, cursor=None):
                return raw_urls, None

            def fetch_content(self, url, *, max_bytes):
                raise AssertionError('not called in discover')

        batch = PinhomeCollector().discover(
            None,
            Bounds(regions=('kebayoran-baru',), min_delay_seconds=0),
            StubBackend(),
        )
        self.assertEqual([r.url for r in batch.refs], list(filtered))


class ScopedDomUnpackerTests(unittest.TestCase):
    def test_sewakost_separates_price_box_from_description_and_redacts_pii(self) -> None:
        html = b'''<html><head><title>Kost Mawar | SewaKost</title></head><body>
          <div class="price-widget">Rp 1.850.000</div>
          <div class="owner-description">
            Deposit Rp 500.000. Listrik token sendiri.
            Hubungi Ibu Sari di 0812-9876-5432 atau +62 813 1111 2222.
          </div>
          <table class="spec-table">
            <tr><th>Tipe Kost</th><td>Putri</td></tr>
            <tr><th>Kamar Mandi</th><td>Dalam</td></tr>
          </table>
          <iframe src="https://maps.google.com/maps?q=-6.24123,106.79876&z=16"></iframe>
        </body></html>'''

        result = unpacker_for('sewakost').unpack(
            html,
            url='https://www.sewakost.com/kost/jakarta/jakarta-selatan/kost-mawar-123',
        )
        self.assertTrue(result.has_structured_price_box)
        self.assertTrue(result.has_coordinate_tokens)
        dom = result.extracted_json['dom_blocks']
        self.assertEqual(dom['price_box_raw'], 'Rp 1.850.000')
        self.assertNotIn('1.850.000', dom['description_raw'])
        self.assertIn('Deposit Rp 500.000', dom['description_raw'])
        self.assertNotIn('0812-9876-5432', dom['description_raw'])
        self.assertNotIn('+62 813 1111 2222', dom['description_raw'])
        self.assertIn('[TELEPON]', dom['description_raw'])
        self.assertEqual(dom['map_pin_raw'], {'lat_token': '-6.24123', 'lon_token': '106.79876'})
        self.assertEqual(
            dom['spec_items'],
            [{'label': 'Tipe Kost', 'value': 'Putri'}, {'label': 'Kamar Mandi', 'value': 'Dalam'}],
        )

    def test_sewakost_never_promotes_description_price_to_price_box(self) -> None:
        html = b'''<html><body>
          <div class="description">Sewa murah Rp 1.500.000 per bulan, hubungi 081234567890</div>
        </body></html>'''

        result = unpacker_for('sewakost').unpack(
            html,
            url='https://www.sewakost.com/kost/jakarta/jakarta-selatan/kost-tanpa-box-999',
        )
        self.assertFalse(result.has_structured_price_box)
        self.assertIsNone(result.extracted_json['dom_blocks']['price_box_raw'])
        self.assertIn('missing_structured_price_box', result.parse_warnings)
        self.assertNotIn('081234567890', result.extracted_json['dom_blocks']['description_raw'])


class CollectAndUnpackBatchTests(unittest.TestCase):
    def test_end_to_end_infokost_custom_http_and_local_blob_store(self) -> None:
        start_url = 'https://infokost.id/kost/jakarta-selatan'
        detail_url = 'https://infokost.id/listings/kost-blok-m-01'
        list_html = b'''<html><body>
          <section class="search-results">
            <a href="/listings/kost-blok-m-01">Kost Blok M 01</a>
          </section>
          <aside class="related-carousel">
            <a href="/listings/carousel-ignored-99">Carousel</a>
          </aside>
        </body></html>'''
        detail_html = (
            '<html><head>'
            '<title>Kost Blok M 01</title>'
            f'<link rel="canonical" href="{detail_url}">'
            '<script type="application/ld+json">'
            '{"@type":"Apartment","geo":{"latitude":"-6.2441","longitude":"106.7981"},'
            '"offers":{"price":2100000,"priceCurrency":"IDR"}}'
            '</script></head><body>'
            '<div class="price-box">Rp 2.100.000 / bulan</div>'
            '<div class="description">Dekat MRT Blok M. Hubungi 0812-1111-2222</div>'
            '</body></html>'
        ).encode('utf-8')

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
        collector = InfokostCollector(start_url=start_url)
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
