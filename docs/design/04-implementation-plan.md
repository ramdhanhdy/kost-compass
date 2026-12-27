# Production Data Platform & Clean-Break Repo Restructuring — Implementation Plan

This plan takes a **clean-break, production-only approach**—dropping all pre-production research scripts, legacy CLIs, synthetic replay/pilot dumps, and frozen-contract workarounds before building the **PostGIS + Object Lake + dbt Sandwich + Pluggable Multi-Provider** platform ([00-platform-hld.md](file:///e:/2026/kost-compass/docs/design/00-platform-hld.md)).

---

## Target Production Repository Layout

```text
kost-compass/
├── docker-compose.yml                  # Local dev stack: PostgreSQL 16 + PostGIS 3.4 (+ optional OSRM)
├── pyproject.toml                      # Clean dependencies: core, [web], [pipeline] (psycopg, boto3, dbt-postgres, dagster, h3), [dev]
├── .env.example                        # DB, R2/Lake, Provider keys (ScaleDown, Exa, Parallel), USD Spend Caps
├── docs/
│   ├── README.md                       # Engineering documentation index
│   ├── ARCHITECTURE.md                 # Live package & runtime overview
│   ├── CONTRACTS.md                    # Evolving internal domain records & invariants (unfrozen)
│   ├── SOURCES.md                      # Empirical website reconnaissance & adapter notes
│   ├── DEPLOYMENT.md                   # Running PostGIS, Dagster, R2 & FastAPI
│   ├── ROADMAP.md                      # Product & engineering milestones
│   ├── decisions/                      # ADRs 0001–0003
│   └── design/                         # HLD (00) & LLDs (01–03)
├── src/kost_compass/
│   ├── contracts/                      # Clean domain models (evolved directly for spatial & amenity fields)
│   ├── decision/                       # Pure stay-horizon financial, gate, threshold & Pareto engine
│   ├── geo.py                          # Geodesic, bounding-box & H3 helpers
│   ├── ingest/
│   │   ├── policy.py & redact.py       # Crawl policies & PII redaction
│   │   ├── importer/                   # Manual CSV/JSONL import
│   │   └── connectors/
│   │       ├── registry.py             # Source configs & crawl rules (absorbed from research/sources/)
│   │       ├── protocol.py             # Bounds, AcquisitionBackend, SourceCollector, SourceUnpacker
│   │       ├── backends/               # custom_http.py, scaledown.py, exa.py, parallel.py, playwright.py
│   │       └── unpackers/              # mamikos.py, rukita.py, cove.py, pinhome.py, infokost.py, sewakost.py
│   ├── evidence/
│   │   ├── router.py                   # Declarative Tier 1 / Tier 2 + Shadow Benchmark task router & USD caps
│   │   ├── reconcile.py                # Per-claim partition_claims() salvage, check_summary(), reconcile()
│   │   └── providers/                  # rules.py (unified), scaledown.py (with built-in wire), exa.py, parallel.py, general.py, template_summary.py
│   ├── warehouse/                      # BlobStore (local/R2), PostGIS schema bootstrap & raw loaders (captures, claims, GIS POIs)
│   ├── routing/                        # H3 Res-9 hex cache + OSRM/Valhalla client + 1.3x geodesic fallback
│   ├── resolution/                     # Entity-matching helpers
│   ├── store/                          # Lightweight SQLite/in-memory store for local dev/demo fixtures
│   └── web/                            # FastAPI app + POST /api/search office-pin spatial endpoint + interactive map UI
├── transform/                          # dbt-postgres project (staging -> snapshots -> intermediate -> marts + WAP tests)
├── orchestration/                      # Dagster asset graph & per-source schedules
├── examples/demo/                      # Minimal 3-room smoke fixture for fast offline UI/decision tests
└── tests/
    ├── core/                           # contracts, decision, geo, invariants
    ├── ingest/                         # policies, redaction, importer, backends, per-source unpacker fixtures
    ├── evidence/                       # unified rules, providers, partition_claims, router, spend caps
    ├── warehouse/                      # blob store & loader unit tests
    ├── web/                            # FastAPI endpoints & spatial search tests
    ├── integration/                    # PostGIS + dbt build + spatial query tests
    └── e2e/                            # Browser UI tests
```

---

## Execution Phases

```mermaid
flowchart LR
    P0["Phase 0<br/>Purge Legacy/Research<br/>& Clean Repo Baseline"] --> P1["Phase 1<br/>Pluggable Backends &<br/>Per-Source Unpackers"]
    P1 --> P2["Phase 2<br/>PostGIS + GIS Layers +<br/>dbt Medallion & WAP Gates"]
    P2 --> P3["Phase 3<br/>Evidence Router, SQL<br/>Benchmarks & Dagster"]
    P3 --> P4["Phase 4<br/>Live Office-Pin, H3 Routing<br/>& Amenity Search UI"]
```

---

### Phase 0: Ruthless Cleanup — Purge Research/Legacy Baggage & Establish Clean Baseline

**Goal:** Strip every experimental script, legacy CLI, synthetic study dump, and backward-compatibility shim so the codebase contains **only** production-bound building blocks.

1. **Delete `src/kost_compass/research/` and Root `research/` Completely:**
   - **Promote the two useful pieces first:**
     - Fold the verified ScaleDown HTTP wire transport (`scaledown_wire.py`) directly into [scaledown.py](file:///e:/2026/kost-compass/src/kost_compass/evidence/providers/scaledown.py).
     - Fold active source metadata from `research/sources/source-registry.json` into `src/kost_compass/ingest/connectors/registry.py`.
   - **Delete outright:**
     - `src/kost_compass/research/` (`legacy/jev.py`, `legacy/ranking.py`, `experiments/pilot.py`, `evaluation/*`) and `research/sources/`.
     - `src/kost_compass/evidence/providers/jev_typed.py` (obsolete free-tier experiment adapter).
     - Legacy CLI subcommands `kost-compass rank` and `kost-compass evaluate` in [cli.py](file:///e:/2026/kost-compass/src/kost_compass/cli.py), `EvaluationReport` / `Metric` records in [contracts/store.py](file:///e:/2026/kost-compass/src/kost_compass/contracts/store.py), and the placeholder `/evaluasi` tab in [web/app.py](file:///e:/2026/kost-compass/src/kost_compass/web/app.py) + `evaluation.html`.
     - `ingest.listings.shareable` coordinate-stripping helper in [listings.py](file:///e:/2026/kost-compass/src/kost_compass/ingest/listings.py) (superseded by ADR 0002).
2. **Delete ~1.5 MB of Synthetic Study Fixtures & Research-Paper Docs:**
   - Delete `examples/pilot/`, `examples/demo/replay/`, `examples/schema-only.json`, `tests/fixtures/legacy/`, and `tests/fixtures/jev-choice-response.json` (retaining only the compact `examples/demo/` smoke offers/scenarios).
   - Delete `docs/experiments/` (pilot CSV/SVG dumps), `docs/METHODOLOGY.md`, `docs/DATA-CARD.md`, and `docs/LIMITATIONS.md`—updating `docs/README.md` and `README.md` to read as a clean production software project rather than an academic study.
   - Remove the *"Contract v1.0 frozen"* restriction in [CONTRACTS.md](file:///e:/2026/kost-compass/docs/CONTRACTS.md) and update references in `03-enrichment-and-spatial-search-lld.md` so benchmarking uses warehouse/SQL marts + a clean `benchmark` CLI rather than the deleted `research.evaluation` module.
3. **Prune & Reorganize `tests/` + Purge Stale Bytecode:**
   - Delete the 9 obsolete legacy/research test suites (`test_jev.py`, `test_legacy_jev.py`, `test_ranking.py`, `test_legacy_ranking.py`, `test_legacy_cli.py`, `test_legacy_geo.py`, `test_experiments_pilot.py`, `test_evaluation_metrics.py`, `test_evaluation_replay.py`).
   - Group remaining production tests cleanly into `tests/core/`, `tests/ingest/`, `tests/evidence/`, `tests/pipeline/`, `tests/web/`, and `tests/e2e/`.
   - Wipe stale `__pycache__` / `*.egg-info` artifacts, update [.env.example](file:///e:/2026/kost-compass/.env.example) and [.gitignore](file:///e:/2026/kost-compass/.gitignore) (adding `transform/target/`, `transform/dbt_packages/`, `.dagster/`), reinstall editable package, verify 100% green tests, and commit the clean baseline.

---

### Phase 1: Pluggable Acquisition Backends & Per-Source Unpackers ([LLD 01](file:///e:/2026/kost-compass/docs/design/01-ingestion-and-adapters-lld.md))

**Goal:** Replace the interim `GenericHtmlConnector` with pluggable acquisition backends and per-source JSONB unpackers that preserve `<script>` hydration state, multi-room arrays, price boxes, and exact coordinates.

1. **Object Lake `BlobStore` (`src/kost_compass/warehouse/blobs.py`):**
   - Content-addressed `sha256` writer/reader supporting local disk (`var/lake/raw/blobs/`) and Cloudflare R2 (`S3CompatibleBlobStore`).
2. **Pluggable `AcquisitionBackend` Adapters (`ingest/connectors/backends/`):**
   - `CustomHttpBackend` (bounded, policy-checked, challenge-aborting direct HTTP).
   - API backend adapters for `ScaleDown`, `Exa`, and `Parallel Search`, emitting `AcquiredPayload` with `payload_format`, `elapsed_ms`, and `cost_usd`.
3. **Per-Source Structural Unpackers (`ingest/connectors/unpackers/`):**
   - `HydrationJsonUnpacker` (`mamikos`, `rukita`, `cove`): extracts `__NUXT__` / `__NEXT_DATA__` multi-room arrays, promo vs. base prices, and exact building coordinates.
   - `JsonLdDomUnpacker` (`pinhome`, `infokost`): scopes Infokost discovery links strictly to primary search results; preserves raw Pinhome coordinate strings verbatim.
   - `ScopedDomUnpacker` (`sewakost`): separates `price_box_raw` from `description_raw`; enforces 10 s crawl delay.
   - Emits `has_structured_price_box` and `has_coordinate_tokens` flags + PII-redacted text.
4. **Verification:**
   - Per-source HTML/hydration/markdown fixture unit tests under `tests/ingest/`.

---

### Phase 2: PostGIS Warehouse, Spatial Reference Loaders & `dbt` Medallion ([LLD 02](file:///e:/2026/kost-compass/docs/design/02-warehouse-and-dbt-lld.md))

**Goal:** Replace the temporary file-based `src/kost_compass/pipeline/` with the real PostgreSQL + PostGIS warehouse, open Jakarta GIS layers, and `dbt` Medallion models + circuit breakers.

1. **PostGIS Infrastructure & Raw Loaders (`src/kost_compass/warehouse/`):**
   - Add `docker-compose.yml` (`postgis/postgis:16-3.4`) and idempotent schema bootstrap (`raw`, `staging`, `snapshots`, `intermediate`, `marts`, `cache`).
   - Build loaders for `raw.<source>_captures`, `raw.admin_polygons` (Jabodetabek *Kelurahan/Kecamatan*), `raw.transit_stops` (MRT, LRT, KRL, TransJakarta), and `raw.osm_pois` (gyms, minimarkets, supermarkets, malls, laundry, dining, clinics, coworking).
   - Remove the interim file-based `staging/clean/publish` code in `src/kost_compass/pipeline/` once warehouse loaders and `dbt` take over.
2. **`transform/` (`dbt-postgres`) Project:**
   - `seeds/active_provider_routing.csv` (active serving vs. shadow benchmark isolation).
   - `models/staging/<source>/stg_<source>__rooms.sql` (enforced dbt contracts, multi-room `UNNEST`, IDR parsing, `text_sha256`), `int_rooms__latest_per_source.sql`, `int_enrichment_queue.sql`.
   - `snapshots/snp_source_rooms.sql` (SCD Type 2 price/term/availability history).
   - `models/intermediate/`:
     - `int_locations__validated.sql` (PostGIS `ST_Contains` + 750 m border buffer -> `location_confidence`).
     - `int_property_surroundings.sql` (PostGIS KNN `<->` distances to rail, busway, gym, mall, minimarket, laundry + `h3_res9_index`).
     - `int_claims__reconciled.sql` (active-provider filter + conflict preservation) & `int_properties__resolved.sql` (cross-site deduplication).
   - `models/marts/` & `tests/`:
     - `fct_active_offers.sql` (`GiST` index + `offer_bundle_base` JSONB), `fct_quarantined_listings.sql`, `fct_extractor_disagreements.sql`, `fct_benchmark_acquisition.sql`, `fct_benchmark_providers.sql`.
     - Blocking WAP tests: `assert_source_retention_threshold`, `assert_no_free_text_rent`, `assert_quarantine_rate_within_cap`, `assert_verified_points_in_jabodetabek`.
3. **Verification:**
   - Integration test loading sample multi-source captures + GIS layers into PostGIS and running `dbt build` green.

---

### Phase 3: Vendor-Agnostic Evidence Router, Shadow Benchmarking & Dagster ([LLD 03 Part A](file:///e:/2026/kost-compass/docs/design/03-enrichment-and-spatial-search-lld.md))

**Goal:** Unify deterministic rules and external/custom providers behind one cached router with SQL-native shadow benchmarking, orchestrated by Dagster.

1. **Single Rule Engine & Per-Claim Salvage:**
   - Consolidate [listings.py](file:///e:/2026/kost-compass/src/kost_compass/ingest/listings.py) regex logic into one canonical `RulesProvider` + `TemplateSummaryProvider`, eliminating duplicate extraction paths.
   - Replace whole-batch rejection in [reconcile.py](file:///e:/2026/kost-compass/src/kost_compass/evidence/reconcile.py) with per-claim `partition_claims()` salvage.
2. **Declarative Multi-Provider Router & Clean Benchmark Scorer:**
   - Build `EvidenceRouter` reading `int_enrichment_queue` and `provider_routing.toml`, dispatching Tier 1 local scripts + Tier 2 active/shadow providers (`ScaleDown`, `Exa`, `Parallel`, general LLMs, or custom local scripts) into `raw.evidence_runs`, `raw.extracted_claims`, and `raw.extracted_summaries` with per-provider concurrency pools and hard USD caps.
   - Add a lean `kost-compass benchmark` command querying `marts.fct_benchmark_acquisition`, `marts.fct_benchmark_providers`, and human-labeled gold tables directly in PostGIS (replacing the deleted 3,000-line file-replay harness).
3. **Dagster Orchestration (`orchestration/`):**
   - Assemble per-source crawl schedules, **dbt Pass 1** (`staging`), **Evidence Router**, and **dbt Pass 2** (`snapshots`, `intermediate`, `marts` + WAP tests) into one Dagster asset lineage graph.
4. **Verification:**
   - Verify 0 external calls on cached `text_sha256` re-runs, clean shadow-provider isolation from `fct_active_offers`, and hard USD spend-cap enforcement.

---

### Phase 4: Live Office-Pin, H3 Routing & Amenity Spatial Search ([LLD 03 Part B](file:///e:/2026/kost-compass/docs/design/03-enrichment-and-spatial-search-lld.md))

**Goal:** Deliver the production spatial search API and interactive map UI for contract/project renters.

1. **Evolve Domain Models & Build H3 Routing Service (`contracts/` & `routing/`):**
   - Evolve `Property` / `Location` records directly to carry `location_confidence` and precomputed transit/amenity surroundings.
   - Implement `RoutingService` backed by `cache.hex_routes` (H3 Res-9 snapping + OSRM/Valhalla matrix client with `1.3x` geodesic fallback).
2. **FastAPI Spatial Search (`POST /api/search`):**
   - Query `marts.fct_active_offers` via PostGIS `ST_DWithin` + amenity distance filters, attach dynamic `Route` records to candidate bundles, and run `kost_compass.decision.compare_offers(bundles, scenario)`.
3. **Interactive Map & Amenity UI (`src/kost_compass/web/`):**
   - Office search / map pin drop, contract stay-month & attendance controls, transit/amenity proximity filters (MRT/LRT/KRL, TransJakarta, gym, minimarket, mall), and honest `location_confidence` badges.
4. **Verification:**
   - End-to-end PostGIS + FastAPI + Playwright UI tests (<150 ms p95 on cached H3 pairs).

---

## Build Status (27 December 2026)

Phases 0 to 3 run end to end on 221 saved pages (459 rooms) and on live pages from five sites. Phase 4 has the search API and the office pin in the current screens; the map is not built.

Where the code differs from the LLDs, the code is right:

- **Unpackers.** One reader per site in `unpackers/sites.py`, all writing `building` and `rooms`. The three strategy classes searched pages for likely keys and took prices from neighbouring listings. Rukita and Infokost keep their data in the Next.js stream, not `__NEXT_DATA__`.
- **Staging.** One macro, `stage_rooms`, serves all six models.
- **Offers.** `marts.fct_active_offers.listing` holds plain facts. `ingest.listings` turns them into the `OfferBundle`; SQL no longer builds it.
- **H3.** Cells are computed in Python, so the warehouse stores none. Estimated routes are never cached.
- **Enrichment queue.** A text is queued until the current local rules have read it. Bump `rules-N` in `providers/rules.py` and the seed when the rules change.
- **Orchestration.** The steps live in `kost_compass/refresh.py`; Dagster and the CLI both call them.
- **Mamikos** is loaded from saved pages only.
