# LLD 02: PostGIS Warehouse Schemas, dbt Layers, Snapshots & Quality Gates

- **Document ID:** `DESIGN-02`
- **Parent HLD:** [00 — Data Platform HLD](00-platform-hld.md)
- **Upstream Producer:** [01 — Ingestion & Adapters LLD](01-ingestion-and-adapters-lld.md)
- **Sibling Bridge:** [03 — AI Enrichment & Spatial Search LLD](03-enrichment-and-spatial-search-lld.md)

---

## 1. PostgreSQL + PostGIS Schema Layout

One PostgreSQL database (with `CREATE EXTENSION IF NOT EXISTS postgis;`) hosts six logical schemas with strict write ownership:

| Schema | Writer | Materialization | Purpose |
|---|---|---|---|
| `raw` | Python workers (`collect`/`unpack`, `evidence`, GIS loader) | Append-only tables | Immutable landing zone for unpacked source JSONB, AI/rule claims, and open GIS reference layers. |
| `staging` | `dbt` (Pass 1) | Views / incremental tables | 1:1 per-source JSONB normalization into a uniform room contract + enrichment queue view. |
| `snapshots` | `dbt snapshot` (Pass 2) | SCD Type 2 tables | Automatic historical tracking (`dbt_valid_from`, `dbt_valid_to`) whenever price, promo, terms, or availability change. |
| `intermediate` | `dbt` (Pass 2) | Ephemeral / tables | Coordinate polygon validation, POI/transit KNN spatial joins, claim reconciliation, and cross-site entity deduplication. |
| `marts` | `dbt` (Pass 2, gated by WAP tests) | Indexed tables (`GiST` + `B-Tree`) | Gold serving tables for FastAPI spatial search, quarantine auditing, and AI disagreement analytics. |
| `cache` | FastAPI / Routing worker | Unlogged / standard table with TTL | H3 hexagon-pair travel time & distance cache (`cache.hex_routes`). |

---

## 2. `raw` Schema DDLs (Landing Zone)

### 2.1 Per-Source Captures (`raw.<source>_captures`)
One table per source (`raw.mamikos_captures`, `raw.rukita_captures`, `raw.cove_captures`, `raw.pinhome_captures`, `raw.infokost_captures`, `raw.sewakost_captures`) so schema or volume spikes on one platform never contend with others:

```sql
CREATE TABLE IF NOT EXISTS raw.mamikos_captures (
    capture_id               TEXT PRIMARY KEY,
    run_id                   TEXT NOT NULL,
    source_url               TEXT NOT NULL,
    canonical_url            TEXT,
    acquisition_provider     TEXT NOT NULL,              -- e.g. 'scaledown', 'exa', 'parallel', 'custom_http', 'custom_playwright'
    acquisition_version      TEXT NOT NULL,
    payload_format           TEXT NOT NULL CHECK (payload_format IN ('raw_html', 'rendered_dom', 'provider_markdown', 'provider_json')),
    is_shadow_benchmark      BOOLEAN NOT NULL DEFAULT FALSE,
    artifact_role            TEXT NOT NULL CHECK (artifact_role IN ('discovery_page', 'detail_page', 'api_json')),
    http_status              INTEGER NOT NULL,
    fetched_at               TIMESTAMPTZ NOT NULL,
    fetch_elapsed_ms         INTEGER,
    acquisition_cost_usd     NUMERIC(10,6),              -- 0 for custom self-hosted scripts; billed USD for external APIs
    blob_sha256              TEXT NOT NULL,
    blob_uri                 TEXT NOT NULL,
    unpacker_version         TEXT NOT NULL,
    extraction_strategy      TEXT NOT NULL,
    has_structured_price_box BOOLEAN NOT NULL,
    has_coordinate_tokens    BOOLEAN NOT NULL,
    extracted_json           JSONB NOT NULL,
    parse_warnings           TEXT[] NOT NULL DEFAULT '{}',
    loaded_at                TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_mamikos_captures_fetched ON raw.mamikos_captures (fetched_at DESC);
CREATE INDEX IF NOT EXISTS idx_mamikos_captures_url ON raw.mamikos_captures (source_url, fetched_at DESC);
CREATE INDEX IF NOT EXISTS idx_mamikos_captures_provider ON raw.mamikos_captures (acquisition_provider, is_shadow_benchmark);
```

### 2.2 Provider Run Envelopes, Extracted Claims & Summaries (`raw.evidence_runs`, `raw.extracted_claims`, `raw.extracted_summaries`)

To allow swapping or benchmarking any combination of providers (`rules`, `scaledown`, `exa`, `parallel`, general LLMs, or custom local Python scripts) across `extract`, `classify`, and `summarize` **without schema migrations**, `provider` is an open identifier rather than a hardcoded SQL enum, and execution envelopes are tracked separately from unpacked claims/summaries:

```sql
CREATE TABLE IF NOT EXISTS raw.evidence_runs (
    replay_key          TEXT PRIMARY KEY,               -- sha256(task + input_digest + policy_scope + provider_info_json)
    task                TEXT NOT NULL CHECK (task IN ('extract', 'classify', 'summarize')),
    input_id            TEXT NOT NULL,
    input_digest        TEXT NOT NULL,                  -- text_sha256 for extract/classify; claims+text digest for summarize
    provider            TEXT NOT NULL,                  -- open identifier: 'rules', 'scaledown', 'exa', 'parallel', 'custom_ner', etc.
    model               TEXT,
    provider_version    TEXT NOT NULL,                  -- prompt_version + wire/script version
    prompt_digest       TEXT NOT NULL,
    schema_digest       TEXT NOT NULL,
    delivery            TEXT NOT NULL CHECK (delivery IN ('local', 'remote', 'cached_replay')),
    status              TEXT NOT NULL,                  -- 'succeeded', 'invalid', 'retryable', 'denied', 'terminal'
    attempts            INTEGER NOT NULL,
    elapsed_ms          INTEGER NOT NULL,
    input_tokens        INTEGER,
    output_tokens       INTEGER,
    cost_usd            NUMERIC(10,6),                  -- 0 for local custom scripts
    billing_uncertain   BOOLEAN NOT NULL DEFAULT FALSE,
    review_required     BOOLEAN NOT NULL DEFAULT FALSE,
    error_category      TEXT,
    error_message       TEXT,
    raw_artifact_uri    TEXT,
    executed_at         TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_evidence_runs_input ON raw.evidence_runs (input_digest, task, provider);

CREATE TABLE IF NOT EXISTS raw.extracted_claims (
    claim_uid           TEXT PRIMARY KEY,               -- deterministic hash of (replay_key, field, span_start, span_end)
    replay_key          TEXT NOT NULL REFERENCES raw.evidence_runs(replay_key),
    text_sha256         TEXT NOT NULL,
    provider            TEXT NOT NULL,
    provider_version    TEXT NOT NULL,
    task                TEXT NOT NULL CHECK (task IN ('extract', 'classify')),
    field               TEXT NOT NULL,                  -- matches ClaimField / ClassificationField in CONTRACTS.md
    raw_quote           TEXT,
    span_start          INTEGER,
    span_end            INTEGER,
    normalized_value    JSONB,                          -- integer IDR, boolean, months, or canonical label string
    unit                TEXT NOT NULL,
    value_bound         TEXT NOT NULL DEFAULT 'exact',
    confidence          NUMERIC(4,3),                   -- NULL for deterministic scripts; 0.000..1.000 for probabilistic models
    probabilities       JSONB,                          -- optional label distribution for Brier / calibration scoring
    span_verified       BOOLEAN NOT NULL,
    rejection_code      TEXT,                           -- NULL when valid; e.g. 'span_mismatch', 'unsupported_amount'
    has_instructions    BOOLEAN NOT NULL DEFAULT FALSE,
    extracted_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_extracted_claims_text ON raw.extracted_claims (text_sha256, provider, provider_version);
CREATE INDEX IF NOT EXISTS idx_extracted_claims_replay ON raw.extracted_claims (replay_key);

CREATE TABLE IF NOT EXISTS raw.extracted_summaries (
    replay_key          TEXT PRIMARY KEY REFERENCES raw.evidence_runs(replay_key),
    input_digest        TEXT NOT NULL,
    provider            TEXT NOT NULL,
    provider_version    TEXT NOT NULL,
    summary_text        TEXT NOT NULL,
    claim_ids           TEXT[] NOT NULL,
    from_template       BOOLEAN NOT NULL,               -- TRUE for deterministic custom script summaries
    summary_verified    BOOLEAN NOT NULL,               -- check_summary(): cites only given claims & invents no IDR amounts
    rejection_code      TEXT,
    extracted_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
```

### 2.3 Spatial Reference Tables (`raw.admin_polygons`, `raw.transit_stops`, `raw.osm_pois`)

```sql
CREATE TABLE IF NOT EXISTS raw.admin_polygons (
    admin_id        TEXT PRIMARY KEY,
    province_name   TEXT NOT NULL,
    city_name       TEXT NOT NULL,          -- e.g. 'Jakarta Selatan', 'Depok'
    kecamatan_name  TEXT NOT NULL,          -- e.g. 'Kebayoran Baru', 'Setiabudi'
    kelurahan_name  TEXT,
    geom            GEOGRAPHY(MultiPolygon, 4326) NOT NULL,
    centroid        GEOGRAPHY(Point, 4326) NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_admin_polygons_geom ON raw.admin_polygons USING GIST (geom);

CREATE TABLE IF NOT EXISTS raw.transit_stops (
    stop_id         TEXT PRIMARY KEY,
    network         TEXT NOT NULL CHECK (network IN ('mrt', 'lrt', 'krl', 'transjakarta_brt')),
    line_name       TEXT,
    stop_name       TEXT NOT NULL,
    geom            GEOGRAPHY(Point, 4326) NOT NULL,
    refreshed_at    TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_transit_stops_geom ON raw.transit_stops USING GIST (geom);

CREATE TABLE IF NOT EXISTS raw.osm_pois (
    poi_id              TEXT PRIMARY KEY,   -- e.g. 'osm-node-12345678'
    amenity_category    TEXT NOT NULL,      -- 'minimarket', 'supermarket', 'gym', 'mall', 'laundry', 'food_court_warung', 'healthcare', 'coworking'
    display_name        TEXT,
    brand               TEXT,
    geom                GEOGRAPHY(Point, 4326) NOT NULL,
    refreshed_at        TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_osm_pois_cat_geom ON raw.osm_pois USING GIST (geom);
CREATE INDEX IF NOT EXISTS idx_osm_pois_category ON raw.osm_pois (amenity_category);
```

---

## 3. dbt Layer Specifications (`transform/`)

```mermaid
flowchart TD
    subgraph Raw["raw schema"]
        rc["raw.<source>_captures"]
        ec["raw.extracted_claims"]
        ap["raw.admin_polygons"]
        ts["raw.transit_stops"]
        op["raw.osm_pois"]
    end

    subgraph Staging["dbt Pass 1: staging"]
        stg["stg_<source>__rooms<br/>(6 per-source models)"]
        uni["int_rooms__latest_per_source"]
        eq["int_enrichment_queue"]
    end

    subgraph Core["dbt Pass 2: snapshots & intermediate"]
        snp["snp_source_rooms (SCD2)"]
        loc["int_locations__validated"]
        sur["int_property_surroundings"]
        clm["int_claims__reconciled"]
        res["int_properties__resolved"]
    end

    subgraph Marts["dbt Pass 2: marts (WAP Gated)"]
        act["marts.fct_active_offers"]
        hist["marts.fct_offer_price_history"]
        quar["marts.fct_quarantined_listings"]
        dis["marts.fct_extractor_disagreements"]
    end

    rc --> stg --> uni --> eq
    uni --> snp
    uni --> loc
    ap --> loc
    loc --> sur
    ts --> sur
    op --> sur
    uni --> clm
    ec --> clm
    loc --> res
    clm --> act
    sur --> act
    res --> act
    snp --> hist
    uni --> quar
    clm --> dis
```

### 3.1 `staging` Layer (`models/staging/<source>/stg_<source>__rooms.sql`)

**Rule:** All source-specific JSON paths and HTML quirks end here. Every `stg_<source>__rooms` model enforces a **dbt model contract** (`contract: { enforced: true }`) outputting the exact same grain: **one row per `(source_id, source_room_key, capture_id)`**.

| Column | Type | Normalization Rule |
|---|---|---|
| `source_id` | `TEXT` | `'mamikos'`, `'rukita'`, `'cove'`, `'pinhome'`, `'infokost'`, `'sewakost'` |
| `source_room_key` | `TEXT` | Stable vendor room ID or canonical room URL (unnested per room variant on Rukita/Mamikos/Cove) |
| `source_building_key` | `TEXT` | Parent building slug/ID when available; defaults to `source_room_key` |
| `capture_id` | `TEXT` | FK to `raw.<source>_captures` |
| `canonical_url` | `TEXT` | Direct public link to the room/listing |
| `observed_at` | `TIMESTAMPTZ` | `fetched_at` in UTC |
| `building_title` | `TEXT` | Trimmed building/listing name |
| `room_variant_label` | `TEXT` | e.g. `'Pocket Single'`, `'Tipe A'`, or `NULL` |
| `gender_policy` | `TEXT` | `'putri'`, `'putra'`, `'campur'`, or `NULL` |
| `advertised_area_raw` | `TEXT` | District/area string claimed on the listing |
| `raw_lat_token` / `raw_lon_token` | `TEXT` | Raw coordinate strings preserved for audit |
| `parsed_lat` / `parsed_lon` | `DOUBLE PRECISION` | Parsed floats if syntactically valid and within `[-11.5, 6.5]` / `[94.0, 141.5]`; else `NULL` |
| `price_box_raw` | `TEXT` | Exact display string from structured price widget |
| `price_idr` | `BIGINT` | Integer rupiah from structured price widget/hydration only (`>= 100000`); `NULL` if missing |
| `promo_price_idr` | `BIGINT` | First-month / promotional rent if stated separately in structured payload |
| `billing_period` | `TEXT` | `'month'`, `'year'`, `'day'`, or `'unknown'` |
| `price_period_stated` | `BOOLEAN` | `TRUE` if source explicitly named the period; `FALSE` when inferred (e.g. SewaKost bare numbers) |
| `is_from_price` | `BOOLEAN` | `TRUE` if labeled *"Mulai dari"* / starting-at price (`bound = 'at_least'`) |
| `structured_min_months` | `INTEGER` | Minimum stay from structured form field (before free-text override reconciliation) |
| `structured_availability` | `TEXT` | `'available'`, `'full'`, or `'unknown'` from structured badge/count |
| `redacted_text` | `TEXT` | PII-redacted title + structured header + owner description |
| `text_sha256` | `TEXT` | `'sha256:' || encode(sha256(convert_to(redacted_text, 'UTF8')), 'hex')` |

`int_rooms__latest_per_source` filters `is_shadow_benchmark = FALSE` and selects the most recent `observed_at` row per `(source_id, source_room_key)` within the active freshness window (shadow acquisition captures flow exclusively to `marts.fct_benchmark_acquisition`).

### 3.2 `snapshots` Layer (`snapshots/snp_source_rooms.sql`)

Replaces hand-rolled version diffing with standard dbt SCD Type 2 history:

```sql
{% snapshot snp_source_rooms %}
{{
    config(
      target_schema='snapshots',
      unique_key="source_id || ':' || source_room_key",
      strategy='check',
      check_cols=[
          'price_idr', 'promo_price_idr', 'billing_period',
          'structured_min_months', 'structured_availability', 'text_sha256'
      ],
      invalidate_hard_deletes=True
    )
}}
SELECT * FROM {{ ref('int_rooms__latest_per_source') }}
{% endsnapshot %}
```

### 3.3 `intermediate` Spatial Models

#### `int_locations__validated.sql` (Catching Bad Landlord Pins)
Validates `parsed_lat` / `parsed_lon` against `raw.admin_polygons`:

1. Construct `raw_point = ST_SetSRID(ST_MakePoint(parsed_lon, parsed_lat), 4326)::geography` when both floats exist.
2. Match `advertised_area_raw` to `raw.admin_polygons` (`kecamatan_name` / `kelurahan_name`).
3. Assign `location_confidence` and `serving_geom`:
   - **`verified_point`**: `raw_point` exists and `ST_Contains(claimed_polygon::geometry, raw_point::geometry)` is true, nothing in the written address contradicts it (or listing made no specific district claim and point falls inside Jabodetabek land polygons). `serving_geom = raw_point`.
   - **`border_buffer`**: `raw_point` is outside the named *Kecamatan* polygon by `<= 750 m` (`ST_DWithin(claimed_polygon, raw_point, 750)`—common along Tebet/Setiabudi or Kebayoran/Cilandak borders). `serving_geom = raw_point`.
   - **`district_mismatch`**: `raw_point` is `> 750 m` outside the claimed district (e.g., SewaKost pin dropped in Sumatra or Bekasi while claiming Kebayoran Baru). `serving_geom = NULL` (never used for proximity ranking; `claimed_district_centroid` stored separately for browse context).
   - **`street_point`**: the pin is missing, outside the district, or more than 250 m from the street written in the ad, and that street exists once in the claimed district and reaches at most 250 m from its middle. `serving_geom` = the middle of the street.
   - **`street_mismatch`**: the pin is far from the written street, but the street is too long or too common to place the kost on. `serving_geom = NULL`.
   - A pin within 250 m of its written street is `verified_point`, also when the ad names the neighbouring district.
   - **`malformed_or_missing`**: `parsed_lat` or `parsed_lon` is `NULL` (e.g., Pinhome corrupted JSON-LD tokens). `serving_geom = NULL`.

The written street comes from `ingest/streets.py`, which gives an ad and `raw.osm_streets` one spelling ("IXE", "9 E" and "IX-E" are the same). SewaKost and Pinhome ads carry an address. A place name without "Jalan" or a number ("Cikoko Pancoran") moves nothing, and a namesake street is ignored when the ad and its pin agree on another kelurahan. Checked on 27 December 2026: all 46 pins that Google Maps confirms lie within 150 m of their written street. Nine wrong pins, 262 to 1,891 m off, came within 129 m after the correction.

#### `int_property_surroundings.sql` (Precomputed Transit & Amenity Metrics)
Runs lateral KNN (`<->`) and radius count joins on every unique `serving_geom` (`location_confidence IN ('verified_point', 'border_buffer', 'street_point')`):

- **Rail Transit (`network IN ('mrt', 'lrt', 'krl')`):** `nearest_rail_stop_id`, `nearest_rail_stop_name`, `nearest_rail_network`, `nearest_rail_distance_m`.
- **Bus Rapid Transit (`network = 'transjakarta_brt'`):** `nearest_brt_stop_name`, `nearest_brt_distance_m`.
- **Daily Needs & Lifestyle Distances (meters):**
  - `nearest_minimarket_m`
  - `nearest_supermarket_m`
  - `nearest_gym_m` and `nearest_gym_name`
  - `nearest_mall_m` and `nearest_mall_name`
  - `nearest_laundry_m`
  - `nearest_healthcare_m`
  - `food_places_within_300m` (`COUNT(*)` within `ST_DWithin(..., 300)`)
- **H3 Index Precomputation:** `h3_res9_index` computed once per building coordinate for instant join against `cache.hex_routes` at search time.

### 3.4 `intermediate` Evidence & Entity Resolution Models

#### `int_claims__reconciled.sql` (Active-Provider Routing & Conflict Preservation)
Joins `int_rooms__latest_per_source` against `raw.extracted_claims` **filtered through `seeds/active_provider_routing.csv`** (`task, field, tier, active_provider, active_version, min_confidence`).

- **Active Serving vs. Shadow Benchmark Isolation:**
  - Only claims produced by an `(active_provider, active_version)` entry in `active_provider_routing` participate in building live offers!
  - Running candidate providers (`exa`, `parallel`, `custom_script_v2`, alternative summarizers) on the exact same `text_sha256` corpus populates `raw.evidence_runs` and `raw.extracted_claims` in **shadow mode** without creating spurious `conflicting` statuses in live user results.
  - Promoting a new provider (or switching a field completely to a $0 custom Tier 1 script with Tier 2 set to `none`) is a 1-line edit in `active_provider_routing.csv` followed by `dbt build`.
- **Authority & Gate Rules:**
  - `rent_ordinary` and `rent_promo`: accepted **only** from structured staging columns (`price_idr`, `promo_price_idr`). Any text-provider ordinary rent is ignored.
  - `minimum_commitment`: when both structured form minimum (e.g. 1 month default) and verified owner-text minimum (e.g. `"Min. kos 3 bln"`) exist, retain the **longer** commitment with `status = 'inferred'` and attach both claim IDs (matching the real-ad fix in [`listings.py`](../../src/kost_compass/ingest/listings.py)).
  - Active Tier 2 `classify` gap-fills require `confidence >= min_confidence` (default `0.90`) and are excluded for `availability` unless backed by an extracted room-vacancy span.
- **Conflict Preservation:**
  - Within `(source_id, source_room_key, field)` across **active** providers, if `COUNT(DISTINCT normalized_value) > 1` across valid claims (`span_verified = TRUE` and `has_instructions = FALSE`), set `field_status = 'conflicting'` and `resolved_value = NULL`, retaining all competing claim IDs so `kost_compass.decision` routes the offer to `review`.

#### `int_properties__resolved.sql` (Cross-Source Building & Room Deduplication)
Matches duplicate listings across sites (such as Infokost ↔ Rukita overlap):

- Candidate blocking: rooms within `ST_DWithin(a.serving_geom, b.serving_geom, 80)` (or matching normalized street/brand prefix in the same district) with compatible `gender_policy`.
- Scoring: trigram / token Jaccard similarity on normalized building names (`rukita`, `kost`, `exclusive`, district words stripped) + price proximity (`<= 10%` difference for same room variant).
- High-confidence matches share a canonical `canonical_property_id` and `canonical_room_type_id`, while **preserving each site's `OfferVersion` / `Observation` link** so the renter can see if Mamikos vs. Rukita offers a better promo on the exact same room.

---

## 4. `marts` Layer & Write–Audit–Publish (WAP) Gates

### 4.1 `marts.fct_active_offers` (Primary Serving Table)
Indexed by `USING GIST (serving_geom)`, `(gender_policy, price_idr)`, and `(h3_res9_index)`:

- Contains one active row per valid room offer, carrying:
  - Spatial columns: `serving_geom`, `lat`, `lon`, `h3_res9_index`, `location_confidence`, `kecamatan_name`, and all precomputed transit/amenity distances from `int_property_surroundings`.
  - Financial & contract summary columns for fast SQL pre-filtering (`ordinary_rent_idr`, `billing_period`, `min_commitment_months`, `electricity_treatment`, `has_ac`, `has_private_bathroom`, `advertised_availability`).
  - Pre-serialized `offer_bundle_base` (`JSONB`): a valid [`OfferBundle`](../CONTRACTS.md) (charges, claims with short cited quotes, facilities, observations, property, room_type, location) ready for FastAPI to attach the user's live commute `Route` and pass straight into `compare_offers()`.

### 4.2 `marts.fct_quarantined_listings`
Holds rows excluded from `fct_active_offers` with `quarantine_reason_code` (`missing_or_below_floor_price`, `short_stay_rate_only`, `implausible_price`, `outdated_ad`, `contract_validation_error`, `duplicate_source_key`, `prompt_injection_flagged`).

### 4.2b `marts.fct_kost_ratings` & `marts.fct_survey_checks`
Built from `raw.google_places`, `raw.google_reviews`, `raw.place_matches` and `raw.review_findings` through `int_places__matched`. The first holds the newest rating per kost with its number of reviews. The second counts, per kost and kind of complaint, the reviews of the last three years in which the model is at least 0.7 sure. Matches hang on the ad's address, so they follow a kost when ads merge.

### 4.3 `marts.fct_extractor_disagreements` & Multi-Provider Benchmark Marts
- **`marts.fct_extractor_disagreements`:** Tracks every `(text_sha256, field)` where Tier 1 local rules/scripts and any Tier 2 or shadow provider differed, grouped by normalized quote pattern to prioritize promoting new phrasings into $0 Tier 1 custom scripts.
- **`marts.fct_benchmark_acquisition`:** Compares acquisition backends (`scaledown`, `exa`, `parallel`, `custom_http`, `custom_playwright`) per `(source_id, date_window)` on:
  - Unique valid rooms discovered, `%` preserving structured price boxes (`has_structured_price_box`), `%` yielding `verified_point` PostGIS coordinates, HTTP/timeout failure rate, `p50`/`p95` fetch latency, and **`USD / 1,000 valid rooms`**.
- **`marts.fct_benchmark_providers`:** Aggregates operational & verification telemetry across all active and shadow `extract`, `classify`, and `summarize` providers from `raw.evidence_runs` (`span_verified` rate, `summary_verified` rate, `p50`/`p95` latency, retry rate, and **`USD / 1,000 verified outputs`**), and exports canonical `ReplayRow` JSONL slices for statistical scoring in `kost-compass evaluate`.

### 4.4 Mandatory Pre-Publish `dbt test` Circuit Breakers

Dagster executes `dbt build` against a staging/audit target or inside a transaction and blocks promotion if any critical test fails:

| Test Name | Failure Condition | Why It Exists |
|---|---|---|
| `assert_source_retention_threshold.sql` | For any enabled source, `current_valid_rooms < 0.50 * previous_published_rooms` (when previous >= 15) | Prevents a broken website selector or hydration rename from wiping out half of a source's listings in production. |
| `assert_no_free_text_rent.sql` | Any `rent` charge in `fct_active_offers` whose backing claim has `method != 'structured_price_box'` | Enforces the core financial invariant that free-text numbers never become room rent. |
| `assert_quarantine_rate_within_cap.sql` | `quarantined_count / total_staged_count > 0.15` | Halts publication on systemic parser regressions. |
| `assert_verified_points_in_jabodetabek.sql` | Any `location_confidence IN ('verified_point', 'border_buffer')` outside the service area envelope | Guarantees map search never serves stray overseas/out-of-island pins. |
