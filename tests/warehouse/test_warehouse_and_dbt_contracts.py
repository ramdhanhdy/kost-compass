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
    backfill_legacy_listings,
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

    def test_backfill_legacy_listings_converts_jsonl_into_source_captures(self) -> None:
        sample_rows = [
            {
                'source': 'infokost',
                'url': 'https://infokost.id/listings/example-1',
                'observed_at': '2026-12-26T14:39:56+00:00',
                'title': 'Kost Senopati A',
                'area': 'Kebayoran Baru',
                'lat': -6.2362,
                'lon': 106.8128,
                'precision': 'property',
                'box': 'Rp 3.900.000 / bulan',
                'price_idr': 3900000,
                'price_period': 'month',
                'price_period_stated': True,
                'from_price': False,
                'promo_idr': None,
                'minimum_months': 3,
                'text': 'Kost Senopati A\nAC\nKamar Mandi Dalam',
                'also': [{'source': 'rukita', 'url': 'https://www.rukita.co/place/example-1'}],
                'gender': 'campur',
                'id': 'I32',
            },
            {
                'source': 'sewakost',
                'url': 'https://www.sewakost.com/kost/jakarta/jakarta-selatan/example-2/',
                'observed_at': '2026-12-26T14:45:00+00:00',
                'title': 'Kost Tebet B',
                'area': 'Tebet',
                'lat': None,
                'lon': None,
                'precision': 'unknown',
                'box': 'Rp 1.800.000',
                'price_idr': 1800000,
                'price_period': 'month',
                'price_period_stated': False,
                'from_price': False,
                'promo_idr': None,
                'minimum_months': None,
                'text': 'Kost Tebet B dekat stasiun.',
                'also': [],
                'gender': 'putri',
                'id': 'S04',
            },
        ]

        conn = _RecordingConnection()
        with tempfile.TemporaryDirectory() as tmpdir:
            jsonl_path = Path(tmpdir) / 'listings.jsonl'
            jsonl_path.write_text('\n'.join(json.dumps(r) for r in sample_rows) + '\n', encoding='utf-8')
            counts = backfill_legacy_listings(conn, jsonl_path, run_id='legacy-test-run')

        self.assertEqual(counts, {'infokost': 1, 'sewakost': 1})
        self.assertEqual(len(conn.executed), 2)

        info_sql, info_params = conn.executed[0]
        self.assertIn('INSERT INTO raw.infokost_captures', info_sql)
        self.assertTrue(info_params[0].startswith('legacy-infokost-I32-'))
        self.assertEqual(info_params[4], 'legacy_backfill')
        self.assertFalse(info_params[7])  # is_shadow_benchmark
        self.assertTrue(info_params[17])  # has_structured_price_box
        self.assertTrue(info_params[18])  # has_coordinate_tokens
        extracted = json.loads(info_params[19])
        self.assertEqual(extracted['dom_blocks']['price_idr'], 3900000)
        self.assertEqual(extracted['dom_blocks']['minimum_months'], 3)
        self.assertEqual(extracted['dom_blocks']['map_pin_raw']['lat_token'], '-6.2362')

        sewa_sql, sewa_params = conn.executed[1]
        self.assertIn('INSERT INTO raw.sewakost_captures', sewa_sql)
        self.assertTrue(sewa_params[17])   # has_structured_price_box
        self.assertFalse(sewa_params[18])  # has_coordinate_tokens (lat/lon None)

    def test_backfill_legacy_listings_handles_real_south_jakarta_corpus_if_present(self) -> None:
        real_listings = REPO_ROOT / 'var' / 'private' / 'listings.jsonl'
        if not real_listings.is_file():
            self.skipTest('var/private/listings.jsonl not present in checkout')
        conn = _RecordingConnection()
        counts = backfill_legacy_listings(conn, real_listings, run_id='legacy-real-smoke')
        self.assertGreater(sum(counts.values()), 0)
        self.assertTrue(set(counts).issubset(set(CAPTURE_SOURCES)))
        self.assertEqual(len(conn.executed), sum(counts.values()))


class DbtProjectContractTests(unittest.TestCase):
    def test_docker_compose_and_dbt_config_files_exist(self) -> None:
        compose_path = REPO_ROOT / 'docker-compose.yml'
        self.assertTrue(compose_path.is_file())
        compose_text = compose_path.read_text(encoding='utf-8')
        self.assertIn('postgis/postgis:16-3.4', compose_text)
        self.assertIn('127.0.0.1:5432:5432', compose_text)
        self.assertIn('pg_isready', compose_text)
        self.assertIn('kost_pgdata', compose_text)

        dbt_project = (TRANSFORM_DIR / 'dbt_project.yml').read_text(encoding='utf-8')
        self.assertIn("name: 'kost_compass'", dbt_project)
        self.assertIn("profile: 'kost_compass'", dbt_project)

        profiles = (TRANSFORM_DIR / 'profiles.yml').read_text(encoding='utf-8')
        for env_key in ('KOST_DB_HOST', 'KOST_DB_PORT', 'KOST_DB_USER', 'KOST_DB_PASSWORD', 'KOST_DB_NAME'):
            self.assertIn(env_key, profiles)

    def test_active_provider_routing_seed_isolates_tasks_and_blocks_free_text_rent(self) -> None:
        seed_path = SEEDS_DIR / 'active_provider_routing.csv'
        self.assertTrue(seed_path.is_file())
        with seed_path.open('r', encoding='utf-8', newline='') as fh:
            rows = list(csv.DictReader(fh))

        self.assertGreater(len(rows), 0)
        tasks = {row['task'] for row in rows}
        self.assertEqual(tasks, {'extract', 'classify', 'summarize'})

        fields = {(row['task'], row['field']) for row in rows}
        self.assertNotIn(('extract', 'rent_ordinary'), fields)
        self.assertNotIn(('extract', 'rent_promo'), fields)
        self.assertNotIn(('classify', 'availability'), fields)

    def test_all_six_staging_models_project_exact_uniform_contract_and_enforced_schema(self) -> None:
        schema_yml = (MODELS_DIR / 'staging' / 'schema.yml').read_text(encoding='utf-8')
        self.assertIn('contract:', schema_yml)
        self.assertIn('enforced: true', schema_yml)

        for col in EXPECTED_STAGING_COLUMNS:
            self.assertRegex(
                schema_yml,
                rf'(?m)^\s*-\s*name:\s*{re.escape(col)}\b',
                f'staging schema missing {col}',
            )

        for source_id in CAPTURE_SOURCES:
            model_name = f'stg_{source_id}__rooms'
            model_path = MODELS_DIR / 'staging' / source_id / f'{model_name}.sql'
            self.assertTrue(model_path.is_file(), f'missing staging model {model_path}')
            self.assertIn(f'name: {model_name}', schema_yml)

            sql = model_path.read_text(encoding='utf-8')
            self.assertIn(f"source('raw', '{source_id}_captures')", sql)
            if source_id in ('mamikos', 'rukita', 'cove'):
                self.assertIn('jsonb_array_elements', sql)

            # Verify final SELECT projects all uniform contract columns in order.
            final_select = sql.rsplit('SELECT', 1)[-1]
            for col in EXPECTED_STAGING_COLUMNS:
                self.assertRegex(
                    final_select,
                    rf'\b{re.escape(col)}\b',
                    f'{model_name}.sql final SELECT missing contract column {col}',
                )

    def test_all_refs_and_sources_resolve_across_all_dbt_sql_files(self) -> None:
        defined_models = {p.stem for p in MODELS_DIR.rglob('*.sql')}
        defined_seeds = {p.stem for p in SEEDS_DIR.glob('*.csv')}
        defined_snapshots: set[str] = set()
        for snap_path in SNAPSHOTS_DIR.glob('*.sql'):
            snap_text = snap_path.read_text(encoding='utf-8')
            defined_snapshots.update(re.findall(r'\{%\s*snapshot\s+([a-zA-Z0-9_]+)\s*%\}', snap_text))
        defined_refs = defined_models | defined_seeds | defined_snapshots

        sources_yml = (MODELS_DIR / 'sources.yml').read_text(encoding='utf-8')
        declared_raw_tables = set(re.findall(r'^\s*-\s*name:\s*([a-zA-Z0-9_]+)\s*$', sources_yml, re.MULTILINE))
        declared_raw_tables.discard('raw')

        ref_pattern = re.compile(r"ref\(\s*['\"]([a-zA-Z0-9_]+)['\"]\s*\)")
        source_pattern = re.compile(r"source\(\s*['\"]([a-zA-Z0-9_]+)['\"]\s*,\s*['\"]([a-zA-Z0-9_]+)['\"]\s*\)")

        sql_files = [
            *MODELS_DIR.rglob('*.sql'),
            *SNAPSHOTS_DIR.rglob('*.sql'),
            *TESTS_DIR.rglob('*.sql'),
        ]
        self.assertGreater(len(sql_files), 15)

        for sql_file in sql_files:
            content = sql_file.read_text(encoding='utf-8')
            for target in ref_pattern.findall(content):
                self.assertIn(
                    target,
                    defined_refs,
                    f'{sql_file.relative_to(REPO_ROOT)} references undefined ref({target!r})',
                )
            for src_name, tbl_name in source_pattern.findall(content):
                self.assertEqual(
                    src_name,
                    'raw',
                    f'{sql_file.relative_to(REPO_ROOT)} references unknown source schema {src_name!r}',
                )
                self.assertIn(
                    tbl_name,
                    declared_raw_tables,
                    f'{sql_file.relative_to(REPO_ROOT)} references undeclared raw table {tbl_name!r}',
                )

    def test_key_medallion_models_snapshot_and_wap_tests_meet_lld_invariants(self) -> None:
        latest_sql = (MODELS_DIR / 'staging' / 'int_rooms__latest_per_source.sql').read_text(encoding='utf-8')
        self.assertIn('is_shadow_benchmark = FALSE', latest_sql)

        snapshot_sql = (SNAPSHOTS_DIR / 'snp_source_rooms.sql').read_text(encoding='utf-8')
        self.assertIn('snapshot snp_source_rooms', snapshot_sql)
        self.assertIn("strategy='check'", snapshot_sql)
        self.assertIn('invalidate_hard_deletes=True', snapshot_sql)

        loc_sql = (MODELS_DIR / 'intermediate' / 'int_locations__validated.sql').read_text(encoding='utf-8')
        self.assertIn('ST_Contains', loc_sql)
        self.assertIn('ST_DWithin', loc_sql)
        for confidence in ('verified_point', 'border_buffer', 'district_mismatch', 'malformed_or_missing'):
            self.assertIn(f"'{confidence}'", loc_sql)

        sur_sql = (MODELS_DIR / 'intermediate' / 'int_property_surroundings.sql').read_text(encoding='utf-8')
        self.assertIn('LEFT JOIN LATERAL', sur_sql)
        self.assertIn('<->', sur_sql)
        self.assertIn('food_places_within_300m', sur_sql)
        self.assertIn('h3_res9_index', sur_sql)

        clm_sql = (MODELS_DIR / 'intermediate' / 'int_claims__reconciled.sql').read_text(encoding='utf-8')
        self.assertIn("ref('active_provider_routing')", clm_sql)
        self.assertIn("'conflicting'", clm_sql)
        self.assertIn('GREATEST(r.structured_min_months, p.text_min_months)', clm_sql)

        res_sql = (MODELS_DIR / 'intermediate' / 'int_properties__resolved.sql').read_text(encoding='utf-8')
        self.assertIn('ST_DWithin', res_sql)
        self.assertIn('dedupe_radius_meters', res_sql)
        self.assertIn('canonical_property_id', res_sql)

        for mart in EXPECTED_MARTS:
            mart_path = MODELS_DIR / 'marts' / f'{mart}.sql'
            self.assertTrue(mart_path.is_file(), f'missing mart model {mart_path}')

        active_sql = (MODELS_DIR / 'marts' / 'fct_active_offers.sql').read_text(encoding='utf-8')
        self.assertIn('USING GIST (serving_geom)', active_sql)
        self.assertIn('offer_bundle_base', active_sql)

        for wap_file in EXPECTED_WAP_TESTS:
            wap_path = TESTS_DIR / wap_file
            self.assertTrue(wap_path.is_file(), f'missing WAP test {wap_path}')
            self.assertGreater(len(wap_path.read_text(encoding='utf-8').strip()), 50)


if __name__ == '__main__':
    unittest.main()
