"""Unit and contract tests for PostGIS warehouse DDL, loaders, and dbt medallion structure."""

from __future__ import annotations

import csv
import json
import re
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import patch

from kost_compass.warehouse.loaders import (
    load_admin_polygons,
    load_captures,
    load_evidence_runs,
    load_osm_pois,
    load_transit_stops,
)
from kost_compass.warehouse.schema import (
    CAPTURE_SOURCES,
    CAPTURE_TABLES,
    SCHEMAS,
    bootstrap_warehouse,
    capture_table_ddl,
    connect_warehouse,
    render_warehouse_ddl,
    resolve_capture_table,
    warehouse_ddl_statements,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
TRANSFORM_DIR = REPO_ROOT / 'transform'
MODELS_DIR = TRANSFORM_DIR / 'models'
SEEDS_DIR = TRANSFORM_DIR / 'seeds'
SNAPSHOTS_DIR = TRANSFORM_DIR / 'snapshots'
TESTS_DIR = TRANSFORM_DIR / 'tests'

EXPECTED_STAGING_COLUMNS: tuple[str, ...] = (
    'source_id',
    'source_room_key',
    'source_building_key',
    'capture_id',
    'canonical_url',
    'observed_at',
    'building_title',
    'room_variant_label',
    'gender_policy',
    'advertised_area_raw',
    'photo_url',
    'raw_lat_token',
    'raw_lon_token',
    'parsed_lat',
    'parsed_lon',
    'price_box_raw',
    'price_idr',
    'promo_price_idr',
    'billing_period',
    'price_period_stated',
    'is_from_price',
    'structured_min_months',
    'structured_availability',
    'redacted_text',
    'text_sha256',
)

EXPECTED_WAP_TESTS: tuple[str, ...] = (
    'assert_source_retention_threshold.sql',
    'assert_no_free_text_rent.sql',
    'assert_quarantine_rate_within_cap.sql',
    'assert_verified_points_in_jabodetabek.sql',
)

EXPECTED_MARTS: tuple[str, ...] = (
    'fct_active_offers',
    'fct_quarantined_listings',
    'fct_extractor_disagreements',
    'fct_benchmark_acquisition',
    'fct_benchmark_providers',
)


class _RecordingCursor:
    def __init__(self, log: list[tuple[str, Any]], rowcount: int = 1) -> None:
        self._log = log
        self.rowcount = rowcount
        self.closed = False

    def execute(self, sql: str, params: Any = None) -> None:
        self._log.append((sql, params))

    def close(self) -> None:
        self.closed = True

    def __enter__(self) -> _RecordingCursor:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()


class _RecordingConnection:
    def __init__(self, rowcount: int = 1) -> None:
        self.executed: list[tuple[str, Any]] = []
        self.commits = 0
        self._rowcount = rowcount

    def cursor(self) -> _RecordingCursor:
        return _RecordingCursor(self.executed, rowcount=self._rowcount)

    def commit(self) -> None:
        self.commits += 1


class WarehouseSchemaTests(unittest.TestCase):
    def test_ddl_covers_extension_schemas_tables_and_gist_indexes(self) -> None:
        ddl_statements = warehouse_ddl_statements()
        full_ddl = render_warehouse_ddl()

        self.assertEqual(ddl_statements[0], 'CREATE EXTENSION IF NOT EXISTS postgis;')
        for schema in SCHEMAS:
            self.assertIn(f'CREATE SCHEMA IF NOT EXISTS {schema};', ddl_statements)

        for source_id in CAPTURE_SOURCES:
            table = CAPTURE_TABLES[source_id]
            self.assertIn(f'CREATE TABLE IF NOT EXISTS {table}', full_ddl)
            for col in (
                'acquisition_provider',
                'payload_format',
                'is_shadow_benchmark',
                'has_structured_price_box',
                'has_coordinate_tokens',
                'extracted_json',
                'parse_warnings',
            ):
                self.assertIn(col, capture_table_ddl(source_id)[0])
            self.assertIn(f'idx_{source_id}_captures_fetched', full_ddl)
            self.assertIn(f'idx_{source_id}_captures_url', full_ddl)
            self.assertIn(f'idx_{source_id}_captures_provider', full_ddl)

        for table in (
            'raw.evidence_runs',
            'raw.extracted_claims',
            'raw.extracted_summaries',
            'raw.admin_polygons',
            'raw.transit_stops',
            'raw.osm_pois',
            'cache.hex_routes',
        ):
            self.assertIn(f'CREATE TABLE IF NOT EXISTS {table}', full_ddl)

        self.assertIn('idx_admin_polygons_geom ON raw.admin_polygons USING GIST (geom)', full_ddl)
        self.assertIn('idx_transit_stops_geom ON raw.transit_stops USING GIST (geom)', full_ddl)
        self.assertIn('idx_osm_pois_cat_geom ON raw.osm_pois USING GIST (geom)', full_ddl)

    def test_bootstrap_warehouse_executes_all_statements_and_commits(self) -> None:
        conn = _RecordingConnection()
        count = bootstrap_warehouse(conn)

        expected = warehouse_ddl_statements()
        self.assertEqual(count, len(expected))
        self.assertEqual([sql for sql, _ in conn.executed], list(expected))
        self.assertEqual(conn.commits, 1)

    def test_resolve_capture_table_rejects_unlisted_source(self) -> None:
        self.assertEqual(resolve_capture_table('mamikos'), 'raw.mamikos_captures')
        with self.assertRaises(ValueError):
            resolve_capture_table('papikost')
        with self.assertRaises(ValueError):
            resolve_capture_table('mamikos; DROP TABLE raw.mamikos_captures;--')

    def test_connect_warehouse_lazy_imports_psycopg_with_clear_error(self) -> None:
        with patch.dict(sys.modules, {'psycopg': None}):
            with self.assertRaises(ImportError) as ctx:
                connect_warehouse('postgresql://kost:kost_local_dev@127.0.0.1:5432/kost_compass')
        self.assertIn('psycopg', str(ctx.exception))
        self.assertIn('pipeline', str(ctx.exception))


class WarehouseLoadersTests(unittest.TestCase):
    def test_load_captures_validates_allowlist_and_parameterizes_sql(self) -> None:
        conn = _RecordingConnection()
        with self.assertRaises(ValueError):
            load_captures(conn, 'mamikos; DROP TABLE raw.mamikos_captures;--', [{'capture_id': 'x'}])
        self.assertEqual(conn.executed, [])
        self.assertEqual(conn.commits, 0)

        inserted = load_captures(
            conn,
            'mamikos',
            [
                {
                    'capture_id': 'cap-mamikos-1',
                    'run_id': 'run-1',
                    'source_url': 'https://mamikos.com/room/kost-a',
                    'canonical_url': 'https://mamikos.com/room/kost-a',
                    'acquisition_provider': 'custom_http',
                    'acquisition_version': 'http-1',
                    'payload_format': 'raw_html',
                    'is_shadow_benchmark': False,
                    'artifact_role': 'detail_page',
                    'http_status': 200,
                    'fetched_at': '2026-12-27T05:00:00+00:00',
                    'fetch_elapsed_ms': 320,
                    'acquisition_cost_usd': Decimal('0.000000'),
                    'blob_sha256': 'sha256:' + 'a' * 64,
                    'blob_uri': 'var/lake/raw/blobs/sha256=aa/' + 'a' * 64 + '.bin',
                    'unpacker_version': 'mamikos-1',
                    'extraction_strategy': 'hydration_json',
                    'has_structured_price_box': True,
                    'has_coordinate_tokens': True,
                    'extracted_json': {'hydration': {'rooms': [{'room_id': 'r1'}]}},
                    'parse_warnings': ('minor_note',),
                }
            ],
        )

        self.assertEqual(inserted, 1)
        self.assertEqual(conn.commits, 1)
        sql, params = conn.executed[0]
        self.assertIn('INSERT INTO raw.mamikos_captures', sql)
        self.assertIn('ON CONFLICT (capture_id) DO NOTHING', sql)
        self.assertEqual(params[0], 'cap-mamikos-1')
        self.assertEqual(json.loads(params[19]), {'hydration': {'rooms': [{'room_id': 'r1'}]}})
        self.assertEqual(params[20], ['minor_note'])

    def test_load_evidence_runs_claims_and_summaries_atomically(self) -> None:
        conn = _RecordingConnection()
        counts = load_evidence_runs(
            conn,
            runs=[
                {
                    'replay_key': 'sha256:' + '1' * 64,
                    'task': 'extract',
                    'input_id': 'txt-1',
                    'input_digest': 'sha256:' + '2' * 64,
                    'provider': 'rules',
                    'model': None,
                    'provider_version': 'rules-1',
                    'prompt_digest': 'sha256:' + '3' * 64,
                    'schema_digest': 'sha256:' + '4' * 64,
                    'delivery': 'local',
                    'status': 'succeeded',
                    'attempts': 1,
                    'elapsed_ms': 2,
                    'cost_usd': Decimal('0.000000'),
                }
            ],
            claims=[
                {
                    'claim_uid': 'clm-1',
                    'replay_key': 'sha256:' + '1' * 64,
                    'text_sha256': 'sha256:' + '2' * 64,
                    'provider': 'rules',
                    'provider_version': 'rules-1',
                    'task': 'extract',
                    'field': 'electricity_billing',
                    'raw_quote': 'Listrik token',
                    'span_start': 0,
                    'span_end': 13,
                    'normalized_value': 'separate',
                    'unit': 'label',
                    'span_verified': True,
                }
            ],
            summaries=[
                {
                    'replay_key': 'sha256:' + '1' * 64,
                    'input_digest': 'sha256:' + '2' * 64,
                    'provider': 'template_summary',
                    'provider_version': 'template-1',
                    'summary_text': 'Listrik token terpisah.',
                    'claim_ids': ('clm-1',),
                    'from_template': True,
                    'summary_verified': True,
                }
            ],
        )

        self.assertEqual(counts, {'runs': 1, 'claims': 1, 'summaries': 1})
        self.assertEqual(conn.commits, 1)
        self.assertIn('INSERT INTO raw.evidence_runs', conn.executed[0][0])
        self.assertIn('INSERT INTO raw.extracted_claims', conn.executed[1][0])
        self.assertIn('INSERT INTO raw.extracted_summaries', conn.executed[2][0])
        self.assertEqual(json.loads(conn.executed[1][1][10]), 'separate')

    def test_load_spatial_reference_tables(self) -> None:
        conn = _RecordingConnection()
        poly_count = load_admin_polygons(
            conn,
            [
                {
                    'type': 'Feature',
                    'id': '3174070',
                    'properties': {
                        'province_name': 'DKI Jakarta',
                        'city_name': 'Jakarta Selatan',
                        'kecamatan_name': 'Kebayoran Baru',
                        'kelurahan_name': 'Senayan',
                    },
                    'geometry': {
                        'type': 'Polygon',
                        'coordinates': [
                            [
                                [106.79, -6.24],
                                [106.82, -6.24],
                                [106.82, -6.22],
                                [106.79, -6.22],
                                [106.79, -6.24],
                            ]
                        ],
                    },
                }
            ],
        )
        stop_count = load_transit_stops(
            conn,
            [
                {
                    'stop_id': 'mrt-senayan',
                    'network': 'mrt',
                    'line_name': 'North-South',
                    'stop_name': 'Stasiun MRT Senayan Mastercard',
                    'lat': -6.2267,
                    'lon': 106.8025,
                }
            ],
        )
        poi_count = load_osm_pois(
            conn,
            [
                {
                    'poi_id': 'osm-node-1',
                    'amenity_category': 'gym',
                    'display_name': 'Fitness First SCBD',
                    'brand': 'Fitness First',
                    'lat': -6.2251,
                    'lon': 106.8091,
                }
            ],
        )

        self.assertEqual((poly_count, stop_count, poi_count), (1, 1, 1))
        self.assertIn('ST_GeomFromGeoJSON(%s)', conn.executed[0][0])
        self.assertIn('ON CONFLICT (admin_id) DO UPDATE', conn.executed[0][0])
        self.assertIn('ST_MakePoint(%s, %s)', conn.executed[1][0])
        self.assertEqual(conn.executed[1][1][4:6], (106.8025, -6.2267))  # lon, lat order!
        self.assertIn('INSERT INTO raw.osm_pois', conn.executed[2][0])
        self.assertEqual(conn.executed[2][1][4:6], (106.8091, -6.2251))


if __name__ == '__main__':
    unittest.main()
