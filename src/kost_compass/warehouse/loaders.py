"""Idempotent PEP-249 warehouse loaders for captures, evidence, GIS layers & legacy backfill."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from .schema import resolve_capture_table


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _geojson_dumps(value: Any) -> str:
    if isinstance(value, str):
        # Validate that a pre-serialized GeoJSON string is valid JSON before binding.
        json.loads(value)
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _optional_json_dumps(value: Any) -> str | None:
    if value is None:
        return None
    return _json_dumps(value)


def _with_cursor(conn: Any, fn: Callable[[Any], Any]) -> Any:
    cursor = conn.cursor()
    if isinstance(cursor, AbstractContextManager):
        with cursor as cur:
            return fn(cur)
    try:
        return fn(cursor)
    finally:
        if hasattr(cursor, 'close'):
            cursor.close()


def _count_affected(cursor: Any) -> int:
    rowcount = getattr(cursor, 'rowcount', None)
    if isinstance(rowcount, int) and rowcount >= 0:
        return rowcount
    return 1


def load_captures(
    conn: Any,
    source_id: str,
    captures: Sequence[Mapping[str, Any]],
) -> int:
    """Idempotently load unpacked captures into ``raw.<source_id>_captures``.

    Validates ``source_id`` against the explicit allowlist in ``schema.CAPTURE_TABLES``
    before constructing SQL to eliminate table-name injection risks.
    """
    table = resolve_capture_table(source_id)
    if not captures:
        return 0

    sql = f"""
INSERT INTO {table} (
    capture_id,
    run_id,
    source_url,
    canonical_url,
    acquisition_provider,
    acquisition_version,
    payload_format,
    is_shadow_benchmark,
    artifact_role,
    http_status,
    fetched_at,
    fetch_elapsed_ms,
    acquisition_cost_usd,
    blob_sha256,
    blob_uri,
    unpacker_version,
    extraction_strategy,
    has_structured_price_box,
    has_coordinate_tokens,
    extracted_json,
    parse_warnings
) VALUES (
    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::text[]
)
ON CONFLICT (capture_id) DO NOTHING;
""".strip()

    def _run(cur: Any) -> int:
        affected = 0
        for row in captures:
            warnings = row.get('parse_warnings', ())
            params = (
                row['capture_id'],
                row['run_id'],
                row['source_url'],
                row.get('canonical_url'),
                row['acquisition_provider'],
                row['acquisition_version'],
                row['payload_format'],
                bool(row.get('is_shadow_benchmark', False)),
                row.get('artifact_role', 'detail_page'),
                int(row['http_status']),
                row['fetched_at'],
                row.get('fetch_elapsed_ms'),
                row.get('acquisition_cost_usd'),
                row['blob_sha256'],
                row['blob_uri'],
                row['unpacker_version'],
                row['extraction_strategy'],
                bool(row['has_structured_price_box']),
                bool(row['has_coordinate_tokens']),
                _json_dumps(row['extracted_json']),
                list(warnings) if warnings is not None else [],
            )
            cur.execute(sql, params)
            affected += _count_affected(cur)
        return affected

    inserted = _with_cursor(conn, _run)
    if hasattr(conn, 'commit'):
        conn.commit()
    return inserted


def load_evidence_runs(
    conn: Any,
    runs: Sequence[Mapping[str, Any]],
    claims: Sequence[Mapping[str, Any]] = (),
    summaries: Sequence[Mapping[str, Any]] = (),
) -> dict[str, int]:
    """Idempotently load evidence run envelopes, extracted claims, and summaries in one transaction."""
    run_sql = """
INSERT INTO raw.evidence_runs (
    replay_key,
    task,
    input_id,
    input_digest,
    provider,
    model,
    provider_version,
    prompt_digest,
    schema_digest,
    delivery,
    status,
    attempts,
    elapsed_ms,
    input_tokens,
    output_tokens,
    cost_usd,
    billing_uncertain,
    review_required,
    error_category,
    error_message,
    raw_artifact_uri,
    executed_at
) VALUES (
    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, COALESCE(%s, NOW())
)
ON CONFLICT (replay_key) DO NOTHING;
""".strip()

    claim_sql = """
INSERT INTO raw.extracted_claims (
    claim_uid,
    replay_key,
    text_sha256,
    provider,
    provider_version,
    task,
    field,
    raw_quote,
    span_start,
    span_end,
    normalized_value,
    unit,
    value_bound,
    confidence,
    probabilities,
    span_verified,
    rejection_code,
    has_instructions,
    extracted_at
) VALUES (
    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s::jsonb, %s, %s, %s, COALESCE(%s, NOW())
)
ON CONFLICT (claim_uid) DO NOTHING;
""".strip()

    summary_sql = """
INSERT INTO raw.extracted_summaries (
    replay_key,
    input_digest,
    provider,
    provider_version,
    summary_text,
    claim_ids,
    from_template,
    summary_verified,
    rejection_code,
    extracted_at
) VALUES (
    %s, %s, %s, %s, %s, %s::text[], %s, %s, %s, COALESCE(%s, NOW())
)
ON CONFLICT (replay_key) DO NOTHING;
""".strip()

    if not runs and not claims and not summaries:
        return {'runs': 0, 'claims': 0, 'summaries': 0}

    def _run(cur: Any) -> dict[str, int]:
        counts = {'runs': 0, 'claims': 0, 'summaries': 0}
        for row in runs:
            cur.execute(
                run_sql,
                (
                    row['replay_key'],
                    row['task'],
                    row['input_id'],
                    row['input_digest'],
                    row['provider'],
                    row.get('model'),
                    row['provider_version'],
                    row['prompt_digest'],
                    row['schema_digest'],
                    row['delivery'],
                    row['status'],
                    int(row['attempts']),
                    int(row['elapsed_ms']),
                    row.get('input_tokens'),
                    row.get('output_tokens'),
                    row.get('cost_usd'),
                    bool(row.get('billing_uncertain', False)),
                    bool(row.get('review_required', False)),
                    row.get('error_category'),
                    row.get('error_message'),
                    row.get('raw_artifact_uri'),
                    row.get('executed_at'),
                ),
            )
            counts['runs'] += _count_affected(cur)

        for row in claims:
            cur.execute(
                claim_sql,
                (
                    row['claim_uid'],
                    row['replay_key'],
                    row['text_sha256'],
                    row['provider'],
                    row['provider_version'],
                    row['task'],
                    row['field'],
                    row.get('raw_quote'),
                    row.get('span_start'),
                    row.get('span_end'),
                    _optional_json_dumps(row.get('normalized_value')),
                    row['unit'],
                    row.get('value_bound', 'exact'),
                    row.get('confidence'),
                    _optional_json_dumps(row.get('probabilities')),
                    bool(row['span_verified']),
                    row.get('rejection_code'),
                    bool(row.get('has_instructions', False)),
                    row.get('extracted_at'),
                ),
            )
            counts['claims'] += _count_affected(cur)

        for row in summaries:
            cur.execute(
                summary_sql,
                (
                    row['replay_key'],
                    row['input_digest'],
                    row['provider'],
                    row['provider_version'],
                    row['summary_text'],
                    list(row['claim_ids']),
                    bool(row['from_template']),
                    bool(row['summary_verified']),
                    row.get('rejection_code'),
                    row.get('extracted_at'),
                ),
            )
            counts['summaries'] += _count_affected(cur)

        return counts

    counts = _with_cursor(conn, _run)
    if hasattr(conn, 'commit'):
        conn.commit()
    return counts


def load_admin_polygons(conn: Any, features: Sequence[Mapping[str, Any]]) -> int:
    """Idempotently upsert Jabodetabek admin polygons using PostGIS ``ST_GeomFromGeoJSON``.

    Accepts either standard GeoJSON Feature dicts (``properties`` + ``geometry``)
    or flat dicts containing ``admin_id``, ``province_name``, ``city_name``,
    ``kecamatan_name``, optional ``kelurahan_name``, and ``geometry``/``geojson``.
    """
    if not features:
        return 0

    sql = """
INSERT INTO raw.admin_polygons (
    admin_id,
    province_name,
    city_name,
    kecamatan_name,
    kelurahan_name,
    geom,
    centroid
) VALUES (
    %s,
    %s,
    %s,
    %s,
    %s,
    ST_Multi(ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326))::geography,
    ST_Centroid(ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326))::geography
)
ON CONFLICT (admin_id) DO UPDATE SET
    province_name = EXCLUDED.province_name,
    city_name = EXCLUDED.city_name,
    kecamatan_name = EXCLUDED.kecamatan_name,
    kelurahan_name = EXCLUDED.kelurahan_name,
    geom = EXCLUDED.geom,
    centroid = EXCLUDED.centroid;
""".strip()

    def _run(cur: Any) -> int:
        affected = 0
        for feature in features:
            if 'properties' in feature and 'geometry' in feature:
                props = feature['properties']
                geometry = feature['geometry']
                admin_id = props.get('admin_id') or feature.get('id')
            else:
                props = feature
                geometry = feature.get('geometry') or feature.get('geojson')
                admin_id = feature.get('admin_id')

            if not admin_id:
                raise ValueError('admin polygon feature missing admin_id')
            if geometry is None:
                raise ValueError(f'admin polygon {admin_id!r} missing geometry/geojson')

            geom_json = _geojson_dumps(geometry)
            centroid_geom = props.get('centroid_geojson') or feature.get('centroid_geojson')
            centroid_json = _geojson_dumps(centroid_geom) if centroid_geom is not None else geom_json

            cur.execute(
                sql,
                (
                    str(admin_id),
                    str(props['province_name']),
                    str(props['city_name']),
                    str(props['kecamatan_name']),
                    props.get('kelurahan_name'),
                    geom_json,
                    centroid_json,
                ),
            )
            affected += _count_affected(cur)
        return affected

    upserted = _with_cursor(conn, _run)
    if hasattr(conn, 'commit'):
        conn.commit()
    return upserted


def load_transit_stops(conn: Any, stops: Sequence[Mapping[str, Any]]) -> int:
    """Idempotently upsert public transit stops (MRT, LRT, KRL, TransJakarta BRT)."""
    if not stops:
        return 0

    sql = """
INSERT INTO raw.transit_stops (
    stop_id,
    network,
    line_name,
    stop_name,
    geom,
    refreshed_at
) VALUES (
    %s,
    %s,
    %s,
    %s,
    ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography,
    COALESCE(%s, NOW())
)
ON CONFLICT (stop_id) DO UPDATE SET
    network = EXCLUDED.network,
    line_name = EXCLUDED.line_name,
    stop_name = EXCLUDED.stop_name,
    geom = EXCLUDED.geom,
    refreshed_at = EXCLUDED.refreshed_at;
""".strip()

    def _run(cur: Any) -> int:
        affected = 0
        for stop in stops:
            cur.execute(
                sql,
                (
                    str(stop['stop_id']),
                    str(stop['network']),
                    stop.get('line_name'),
                    str(stop['stop_name']),
                    float(stop['lon']),
                    float(stop['lat']),
                    stop.get('refreshed_at'),
                ),
            )
            affected += _count_affected(cur)
        return affected

    upserted = _with_cursor(conn, _run)
    if hasattr(conn, 'commit'):
        conn.commit()
    return upserted


def load_osm_pois(conn: Any, pois: Sequence[Mapping[str, Any]]) -> int:
    """Idempotently upsert OpenStreetMap / Overture daily-needs & lifestyle POIs."""
    if not pois:
        return 0

    sql = """
INSERT INTO raw.osm_pois (
    poi_id,
    amenity_category,
    display_name,
    brand,
    geom,
    refreshed_at
) VALUES (
    %s,
    %s,
    %s,
    %s,
    ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography,
    COALESCE(%s, NOW())
)
ON CONFLICT (poi_id) DO UPDATE SET
    amenity_category = EXCLUDED.amenity_category,
    display_name = EXCLUDED.display_name,
    brand = EXCLUDED.brand,
    geom = EXCLUDED.geom,
    refreshed_at = EXCLUDED.refreshed_at;
""".strip()

    def _run(cur: Any) -> int:
        affected = 0
        for poi in pois:
            cur.execute(
                sql,
                (
                    str(poi['poi_id']),
                    str(poi['amenity_category']),
                    poi.get('display_name'),
                    poi.get('brand'),
                    float(poi['lon']),
                    float(poi['lat']),
                    poi.get('refreshed_at'),
                ),
            )
            affected += _count_affected(cur)
        return affected

    upserted = _with_cursor(conn, _run)
    if hasattr(conn, 'commit'):
        conn.commit()
    return upserted


def _legacy_row_to_capture(
    row: Mapping[str, Any],
    *,
    raw_line: str,
    line_no: int,
    source_filename: str,
    run_id: str,
) -> dict[str, Any]:
    source_id = str(row['source']).strip().lower()
    resolve_capture_table(source_id)

    digest_hex = hashlib.sha256(raw_line.encode('utf-8')).hexdigest()
    legacy_id = str(row.get('id') or f'line-{line_no}')
    capture_id = f'legacy-{source_id}-{legacy_id}-{digest_hex[:12]}'

    lat = row.get('lat')
    lon = row.get('lon')
    has_coords = lat is not None and lon is not None
    price_box = row.get('box')
    price_idr = row.get('price_idr')
    has_price = bool(price_box) or (price_idr is not None)

    spec_items: list[dict[str, Any]] = []
    if row.get('gender'):
        spec_items.append({'label': 'Tipe Kost', 'value': str(row['gender'])})
    if row.get('minimum_months') is not None:
        spec_items.append({'label': 'Min. Sewa', 'value': f"{row['minimum_months']} Bulan"})
    if row.get('area'):
        spec_items.append({'label': 'Area', 'value': str(row['area'])})

    extracted_json: dict[str, Any] = {
        'page_meta': {
            'title': row.get('title'),
            'canonical_url': row.get('url'),
            'area': row.get('area'),
            'gender': row.get('gender'),
            'legacy_id': legacy_id,
            'coordinate_precision': row.get('precision'),
        },
        'hydration': None,
        'json_ld': [],
        'dom_blocks': {
            'price_box_raw': price_box,
            'promo_box_raw': f"Rp {row['promo_idr']:,}".replace(',', '.') if row.get('promo_idr') is not None else None,
            'price_idr': price_idr,
            'promo_idr': row.get('promo_idr'),
            'price_period': row.get('price_period'),
            'price_period_stated': row.get('price_period_stated'),
            'from_price': bool(row.get('from_price', False)),
            'minimum_months': row.get('minimum_months'),
            'spec_items': spec_items,
            'map_pin_raw': {
                'lat_token': str(lat) if lat is not None else None,
                'lon_token': str(lon) if lon is not None else None,
            },
            'description_raw': row.get('text', ''),
        },
        'discovery_context': {
            'legacy_also': list(row.get('also', ())),
            'legacy_source_file': source_filename,
        },
    }

    return {
        'capture_id': capture_id,
        'run_id': run_id,
        'source_url': row['url'],
        'canonical_url': row['url'],
        'acquisition_provider': 'legacy_backfill',
        'acquisition_version': 'listings-1',
        'payload_format': 'provider_json',
        'is_shadow_benchmark': False,
        'artifact_role': 'detail_page',
        'http_status': 200,
        'fetched_at': row['observed_at'],
        'fetch_elapsed_ms': 0,
        'acquisition_cost_usd': Decimal('0.000000'),
        'blob_sha256': f'sha256:{digest_hex}',
        'blob_uri': f'legacy://{source_filename}#line-{line_no}',
        'unpacker_version': 'legacy-backfill-1',
        'extraction_strategy': 'legacy_jsonl',
        'has_structured_price_box': has_price,
        'has_coordinate_tokens': has_coords,
        'extracted_json': extracted_json,
        'parse_warnings': [],
    }


def backfill_legacy_listings(
    conn: Any,
    listings_jsonl_path: Path,
    *,
    run_id: str | None = None,
) -> dict[str, int]:
    """Convert legacy flat ``listings.jsonl`` rows into ``raw.<source>_captures`` envelopes.

    Loads each source batch idempotently via ``load_captures`` and returns a mapping
    of ``{source_id: inserted_count}``.
    """
    path = Path(listings_jsonl_path)
    effective_run_id = run_id or (
        f"legacy-backfill-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    )

    by_source: dict[str, list[dict[str, Any]]] = {}
    for line_no, raw_line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
        stripped = raw_line.strip()
        if not stripped:
            continue
        row = json.loads(stripped)
        source_id = str(row['source']).strip().lower()
        capture = _legacy_row_to_capture(
            row,
            raw_line=stripped,
            line_no=line_no,
            source_filename=path.name,
            run_id=effective_run_id,
        )
        by_source.setdefault(source_id, []).append(capture)

    counts: dict[str, int] = {}
    for source_id, captures in by_source.items():
        counts[source_id] = load_captures(conn, source_id, captures)
    return counts
