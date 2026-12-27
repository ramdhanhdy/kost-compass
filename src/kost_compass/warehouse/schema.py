"""Idempotent PostgreSQL + PostGIS warehouse schema bootstrap (LLD 02 & LLD 03).

This module has zero hard top-level dependency on ``psycopg``. All DDL
execution functions accept any PEP-249 connection object, while
``connect_warehouse()`` lazy-imports ``psycopg`` on demand with a clear
installation hint.
"""

from __future__ import annotations

import os
from contextlib import AbstractContextManager
from typing import Any

DEFAULT_DATABASE_URL = 'postgresql://kost:kost_local_dev@127.0.0.1:5432/kost_compass'

SCHEMAS: tuple[str, ...] = (
    'raw',
    'staging',
    'snapshots',
    'intermediate',
    'marts',
    'cache',
)

CAPTURE_SOURCES: tuple[str, ...] = (
    'mamikos',
    'rukita',
    'cove',
    'pinhome',
    'infokost',
    'sewakost',
)

CAPTURE_TABLES: dict[str, str] = {
    source_id: f'raw.{source_id}_captures' for source_id in CAPTURE_SOURCES
}


def resolve_capture_table(source_id: str) -> str:
    """Resolve a validated source identifier to its allowlisted capture table."""
    table = CAPTURE_TABLES.get(source_id)
    if table is None:
        allowed = ', '.join(CAPTURE_SOURCES)
        raise ValueError(f'unsupported capture source_id {source_id!r}; expected one of: {allowed}')
    return table


def capture_table_ddl(source_id: str) -> tuple[str, ...]:
    """Return idempotent CREATE TABLE and CREATE INDEX statements for a source capture table."""
    table = resolve_capture_table(source_id)
    create_table = f"""
CREATE TABLE IF NOT EXISTS {table} (
    capture_id               TEXT PRIMARY KEY,
    run_id                   TEXT NOT NULL,
    source_url               TEXT NOT NULL,
    canonical_url            TEXT,
    acquisition_provider     TEXT NOT NULL,
    acquisition_version      TEXT NOT NULL,
    payload_format           TEXT NOT NULL CHECK (payload_format IN ('raw_html', 'rendered_dom', 'provider_markdown', 'provider_json')),
    is_shadow_benchmark      BOOLEAN NOT NULL DEFAULT FALSE,
    artifact_role            TEXT NOT NULL CHECK (artifact_role IN ('discovery_page', 'detail_page', 'api_json')),
    http_status              INTEGER NOT NULL,
    fetched_at               TIMESTAMPTZ NOT NULL,
    fetch_elapsed_ms         INTEGER,
    acquisition_cost_usd     NUMERIC(10,6),
    blob_sha256              TEXT NOT NULL,
    blob_uri                 TEXT NOT NULL,
    unpacker_version         TEXT NOT NULL,
    extraction_strategy      TEXT NOT NULL,
    has_structured_price_box BOOLEAN NOT NULL,
    has_coordinate_tokens    BOOLEAN NOT NULL,
    extracted_json           JSONB NOT NULL,
    parse_warnings           TEXT[] NOT NULL DEFAULT '{{}}',
    loaded_at                TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
""".strip()

    idx_fetched = (
        f'CREATE INDEX IF NOT EXISTS idx_{source_id}_captures_fetched '
        f'ON {table} (fetched_at DESC);'
    )
    idx_url = (
        f'CREATE INDEX IF NOT EXISTS idx_{source_id}_captures_url '
        f'ON {table} (source_url, fetched_at DESC);'
    )
    idx_provider = (
        f'CREATE INDEX IF NOT EXISTS idx_{source_id}_captures_provider '
        f'ON {table} (acquisition_provider, is_shadow_benchmark);'
    )
    return (create_table, idx_fetched, idx_url, idx_provider)


_EVIDENCE_DDL: tuple[str, ...] = (
    """
CREATE TABLE IF NOT EXISTS raw.evidence_runs (
    replay_key          TEXT PRIMARY KEY,
    task                TEXT NOT NULL CHECK (task IN ('extract', 'classify', 'summarize')),
    input_id            TEXT NOT NULL,
    input_digest        TEXT NOT NULL,
    provider            TEXT NOT NULL,
    model               TEXT,
    provider_version    TEXT NOT NULL,
    prompt_digest       TEXT NOT NULL,
    schema_digest       TEXT NOT NULL,
    delivery            TEXT NOT NULL CHECK (delivery IN ('local', 'remote', 'live', 'cached_replay')),
    status              TEXT NOT NULL,
    attempts            INTEGER NOT NULL,
    elapsed_ms          INTEGER NOT NULL,
    input_tokens        INTEGER,
    output_tokens       INTEGER,
    cost_usd            NUMERIC(10,6),
    billing_uncertain   BOOLEAN NOT NULL DEFAULT FALSE,
    review_required     BOOLEAN NOT NULL DEFAULT FALSE,
    error_category      TEXT,
    error_message       TEXT,
    raw_artifact_uri    TEXT,
    executed_at         TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
""".strip(),
    'CREATE INDEX IF NOT EXISTS idx_evidence_runs_input ON raw.evidence_runs (input_digest, task, provider);',
    """
CREATE TABLE IF NOT EXISTS raw.extracted_claims (
    claim_uid           TEXT PRIMARY KEY,
    replay_key          TEXT NOT NULL REFERENCES raw.evidence_runs(replay_key),
    text_sha256         TEXT NOT NULL,
    provider            TEXT NOT NULL,
    provider_version    TEXT NOT NULL,
    task                TEXT NOT NULL CHECK (task IN ('extract', 'classify')),
    field               TEXT NOT NULL,
    raw_quote           TEXT,
    span_start          INTEGER,
    span_end            INTEGER,
    normalized_value    JSONB,
    unit                TEXT NOT NULL,
    value_bound         TEXT NOT NULL DEFAULT 'exact',
    confidence          NUMERIC(4,3),
    probabilities       JSONB,
    span_verified       BOOLEAN NOT NULL,
    rejection_code      TEXT,
    has_instructions    BOOLEAN NOT NULL DEFAULT FALSE,
    extracted_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
""".strip(),
    'CREATE INDEX IF NOT EXISTS idx_extracted_claims_text ON raw.extracted_claims (text_sha256, provider, provider_version);',
    'CREATE INDEX IF NOT EXISTS idx_extracted_claims_replay ON raw.extracted_claims (replay_key);',
    """
CREATE TABLE IF NOT EXISTS raw.extracted_summaries (
    replay_key          TEXT PRIMARY KEY REFERENCES raw.evidence_runs(replay_key),
    input_digest        TEXT NOT NULL,
    provider            TEXT NOT NULL,
    provider_version    TEXT NOT NULL,
    summary_text        TEXT NOT NULL,
    claim_ids           TEXT[] NOT NULL,
    from_template       BOOLEAN NOT NULL,
    summary_verified    BOOLEAN NOT NULL,
    rejection_code      TEXT,
    extracted_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
""".strip(),
)

_SPATIAL_REFERENCE_DDL: tuple[str, ...] = (
    """
CREATE TABLE IF NOT EXISTS raw.admin_polygons (
    admin_id        TEXT PRIMARY KEY,
    province_name   TEXT NOT NULL,
    city_name       TEXT NOT NULL,
    kecamatan_name  TEXT NOT NULL,
    kelurahan_name  TEXT,
    geom            GEOGRAPHY(MultiPolygon, 4326) NOT NULL,
    centroid        GEOGRAPHY(Point, 4326) NOT NULL
);
""".strip(),
    'CREATE INDEX IF NOT EXISTS idx_admin_polygons_geom ON raw.admin_polygons USING GIST (geom);',
    """
CREATE TABLE IF NOT EXISTS raw.transit_stops (
    stop_id         TEXT PRIMARY KEY,
    network         TEXT NOT NULL CHECK (network IN ('mrt', 'lrt', 'krl', 'transjakarta_brt')),
    line_name       TEXT,
    stop_name       TEXT NOT NULL,
    geom            GEOGRAPHY(Point, 4326) NOT NULL,
    refreshed_at    TIMESTAMPTZ NOT NULL
);
""".strip(),
    'CREATE INDEX IF NOT EXISTS idx_transit_stops_geom ON raw.transit_stops USING GIST (geom);',
    """
CREATE TABLE IF NOT EXISTS raw.osm_pois (
    poi_id              TEXT PRIMARY KEY,
    amenity_category    TEXT NOT NULL,
    display_name        TEXT,
    brand               TEXT,
    geom                GEOGRAPHY(Point, 4326) NOT NULL,
    refreshed_at        TIMESTAMPTZ NOT NULL
);
""".strip(),
    'CREATE INDEX IF NOT EXISTS idx_osm_pois_cat_geom ON raw.osm_pois USING GIST (geom);',
    'CREATE INDEX IF NOT EXISTS idx_osm_pois_category ON raw.osm_pois (amenity_category);',
    """
CREATE TABLE IF NOT EXISTS raw.osm_streets (
    street_key      TEXT NOT NULL,
    geom            GEOGRAPHY(Geometry, 4326) NOT NULL,
    middle          GEOGRAPHY(Point, 4326) NOT NULL,
    reach_m         DOUBLE PRECISION NOT NULL
);
""".strip(),
    'CREATE INDEX IF NOT EXISTS idx_osm_streets_key ON raw.osm_streets (street_key);',
)

_PLACES_DDL: tuple[str, ...] = (
    """
CREATE TABLE IF NOT EXISTS raw.place_searches (
    provider        TEXT NOT NULL CHECK (provider IN ('parallel', 'exa')),
    query           TEXT NOT NULL,
    asked_at        TIMESTAMPTZ NOT NULL,
    ad_url          TEXT NOT NULL,
    answer          JSONB NOT NULL,
    cost_usd        NUMERIC(10,6) NOT NULL,
    PRIMARY KEY (provider, query, asked_at)
);
""".strip(),
    'CREATE INDEX IF NOT EXISTS idx_place_searches_ad ON raw.place_searches (ad_url, provider, asked_at DESC);',
    """
CREATE TABLE IF NOT EXISTS raw.google_places (
    place_key       TEXT NOT NULL,
    as_of           DATE NOT NULL,
    name            TEXT NOT NULL,
    rating          NUMERIC(2,1),
    reviews         INTEGER,
    address         TEXT,
    category        TEXT,
    lat             DOUBLE PRECISION,
    lon             DOUBLE PRECISION,
    PRIMARY KEY (place_key, as_of)
);
""".strip(),
    """
CREATE TABLE IF NOT EXISTS raw.google_reviews (
    review_key      TEXT PRIMARY KEY,
    place_key       TEXT NOT NULL,
    stars           INTEGER NOT NULL CHECK (stars BETWEEN 1 AND 5),
    written_on      DATE NOT NULL,
    review_text     TEXT NOT NULL,
    first_seen      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
""".strip(),
    'CREATE INDEX IF NOT EXISTS idx_google_reviews_place ON raw.google_reviews (place_key);',
    """
CREATE TABLE IF NOT EXISTS raw.place_matches (
    ad_url          TEXT NOT NULL,
    place_key       TEXT NOT NULL,
    metres          INTEGER NOT NULL,
    pin_lat         DOUBLE PRECISION NOT NULL,
    pin_lon         DOUBLE PRECISION NOT NULL,
    matched_by      TEXT NOT NULL CHECK (matched_by IN ('person', 'rule')),
    matched_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (ad_url, place_key)
);
""".strip(),
    """
CREATE TABLE IF NOT EXISTS raw.review_findings (
    review_key      TEXT NOT NULL REFERENCES raw.google_reviews(review_key) ON DELETE CASCADE,
    topic           TEXT NOT NULL,
    reader          TEXT NOT NULL,
    probability     NUMERIC(4,3) NOT NULL,
    read_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (review_key, topic, reader)
);
""".strip(),
)

_CACHE_DDL: tuple[str, ...] = (
    """
CREATE TABLE IF NOT EXISTS cache.hex_routes (
    origin_h3           TEXT NOT NULL,
    dest_h3             TEXT NOT NULL,
    mode                TEXT NOT NULL CHECK (mode IN ('transit', 'motorcycle', 'car', 'ride_hailing', 'bicycle', 'walk', 'mixed')),
    road_distance_km    NUMERIC(6,2) NOT NULL,
    outbound_minutes    INTEGER NOT NULL,
    return_minutes      INTEGER NOT NULL,
    route_source        TEXT NOT NULL,
    computed_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (origin_h3, dest_h3, mode)
);
""".strip(),
)


def warehouse_ddl_statements() -> tuple[str, ...]:
    """Return the complete ordered tuple of idempotent PostgreSQL + PostGIS DDL statements."""
    statements: list[str] = ['CREATE EXTENSION IF NOT EXISTS postgis;']
    statements.extend(f'CREATE SCHEMA IF NOT EXISTS {schema};' for schema in SCHEMAS)
    for source_id in CAPTURE_SOURCES:
        statements.extend(capture_table_ddl(source_id))
    statements.extend(_EVIDENCE_DDL)
    statements.extend(_SPATIAL_REFERENCE_DDL)
    statements.extend(_PLACES_DDL)
    statements.extend(_CACHE_DDL)
    return tuple(statements)


def render_warehouse_ddl() -> str:
    """Render all warehouse DDL statements as a single SQL script."""
    return '\n\n'.join(warehouse_ddl_statements()) + '\n'


def connect_warehouse(dsn: str | None = None) -> Any:
    """Open a PostgreSQL connection via lazy-imported ``psycopg``.

    Uses ``dsn`` if provided, otherwise ``KOST_DATABASE_URL``, falling back to
    the local ``docker-compose.yml`` development URL.
    """
    try:
        import psycopg
    except ImportError as exc:
        raise ImportError(
            "psycopg is required to connect to PostgreSQL/PostGIS. "
            "Install the pipeline extra with: pip install -e '.[pipeline]'"
        ) from exc

    resolved_dsn = dsn or os.environ.get('KOST_DATABASE_URL') or DEFAULT_DATABASE_URL
    return psycopg.connect(resolved_dsn)


def bootstrap_warehouse(conn: Any) -> int:
    """Execute all idempotent PostGIS warehouse DDL statements on a PEP-249 connection.

    Returns the number of DDL statements executed.
    """
    statements = warehouse_ddl_statements()
    cursor = conn.cursor()
    if isinstance(cursor, AbstractContextManager):
        with cursor as cur:
            for statement in statements:
                cur.execute(statement)
    else:
        try:
            for statement in statements:
                cursor.execute(statement)
        finally:
            if hasattr(cursor, 'close'):
                cursor.close()

    if hasattr(conn, 'commit'):
        conn.commit()
    return len(statements)
