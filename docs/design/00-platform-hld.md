# Data Platform & Pipeline High-Level Design (HLD)

- **Document ID:** `DESIGN-00`
- **Status:** Target Production Blueprint
- **Related Decisions:** [ADR 0001](../decisions/0001-elt-medallion-dbt-sandwich.md), [ADR 0002](../decisions/0002-exact-coordinates-and-postgis-spatial-serving.md), [ADR 0003](../decisions/0003-gated-scaledown-hybrid-extraction.md)
- **Companion LLDs:** [01 — Ingestion & Adapters](01-ingestion-and-adapters-lld.md), [02 — Warehouse & dbt](02-warehouse-and-dbt-lld.md), [03 — AI Enrichment & Spatial Search](03-enrichment-and-spatial-search-lld.md)

---

## 1. System Purpose & Core Product Scenarios

Kost Compass helps renters—especially professionals on **time-boxed or project-based on-site contracts** (e.g., 3 to 6 months)—make financially and logistically sound boarding-room (*kost*) decisions across fragmented Indonesian listing platforms.

To do that reliably in production, the platform must satisfy four product invariants:

1. **Full stay-horizon financial truth:** Rank rooms by true cash outflow over `stay_months` (ordinary rent, first-month promos, deposits, electricity, minimum lease commitments `beyond_stay_idr`, and signing cash) using the pure deterministic ledger in [`kost_compass.decision`](../CONTRACTS.md).
2. **Evidence-backed facts, never silent guesses:** Every displayed cost, term, or facility traces to an exact structured payload pointer or verified Unicode text span (`verify_span`). Missing facts stay `null` (`unknown`) and produce actionable budget thresholds (`budget_threshold_idr`), never zero.
3. **Arbitrary user-pin & amenity-aware spatial search:** A user can drop a pin or search any office/project site on the map and filter rooms by realistic commute time/cost alongside walking proximity to public transit (MRT, LRT, KRL, TransJakarta) and daily needs (gyms, supermarkets/minimarkets, laundry, shopping malls).
4. **Source & provider fault isolation + zero vendor lock-in:** Schema drift on one website or timeouts/hallucinations from an external API must never corrupt live listings, erase historical price records, or block updates from healthy sources. Acquisition backends and task providers (`extract`, `classify`, `summarize`) must be swappable—between external services (ScaleDown, Exa, Parallel Search, general LLMs) and $0 custom local scripts—and benchmarkable side-by-side in shadow mode.

---

## 2. End-to-End System Context & "dbt Sandwich" Architecture

The platform separates **unstructured I/O & AI extraction (Python)** from **relational & spatial transformation (dbt + PostGIS)** and **pure scenario math (`kost_compass.decision`)**.

```mermaid
flowchart TB
    subgraph Sources["External Data Sources"]
        sites["Kost Platforms<br/>(Mamikos, Rukita, Cove,<br/>Pinhome, Infokost, SewaKost)"]
        gis["Open Spatial Reference<br/>(OSM / Overture POIs,<br/>GTFS Transit, Admin Polygons)"]
        ext_api["Pluggable Acquisition & AI Providers<br/>(ScaleDown, Exa, Parallel Search,<br/>General LLMs, or Local Custom Scripts)"]
    end

    subgraph Storage["Storage & Compute Layer"]
        r2["Cloudflare R2 Object Lake<br/>(Private Bucket: raw/blobs/sha256<br/>& raw provider replies)"]
        pg[("PostgreSQL + PostGIS<br/>Schemas: raw, staging, snapshots,<br/>intermediate, marts, cache")]
    end

    subgraph Orchestration["Dagster Asset Pipeline ('dbt Sandwich')"]
        collect["1. Pluggable Ingest & Unpack<br/>AcquisitionBackend -> R2 blob<br/>+ raw.<source>_captures JSONB"]
        dbt1["2. dbt Pass 1 (Staging)<br/>stg_<source>__rooms<br/>+ int_enrichment_queue"]
        worker["3. Pluggable Evidence Router<br/>Tier 1 Local Rules/Scripts (sync)<br/>Tier 2 Active + Shadow Providers (async)<br/>+ per-claim verify_span() / check_summary()"]
        dbt2["4. dbt Pass 2 (Core, Spatial & Marts)<br/>snp_source_rooms (SCD2)<br/>+ PostGIS polygon & POI joins<br/>+ active-provider reconciliation & dedup<br/>+ WAP dbt test gates & benchmark marts"]
    end

    subgraph Serving["Live Application & Decision Layer"]
        api["FastAPI Spatial Search & UI<br/>(GiST radius/KNN query +<br/>H3-cached OSRM/road routing)"]
        decision["kost_compass.decision<br/>(Pure stay-horizon ledger,<br/>gates, Pareto & thresholds)"]
    end

    sites --> collect
    gis --> collect
    collect <--> ext_api
    collect --> r2
    collect --> pg
    pg --> dbt1 --> worker
    worker <--> ext_api
    worker --> pg
    pg --> dbt2 --> pg
    pg --> api --> decision
```

---

## 3. Technology Stack & Component Roles

| Component | Technology | Role in Production |
|---|---|---|
| **Raw Object Lake** | **Cloudflare R2** *(local `var/lake/` in dev)* | Stores content-addressed (`sha256`) raw HTML, hydration JSON, and ScaleDown wire replies. Zero egress cost; keeps multi-megabyte HTML out of PostgreSQL. |
| **Warehouse & Spatial Store** | **PostgreSQL 16+ with `PostGIS`** | Unified store for `raw` JSONB landing tables, `dbt` transformations, `GEOGRAPHY(Point, 4326)` `GiST` spatial indexes, SCD Type 2 history, and H3 commute route caches. |
| **Transformation & Data Quality** | **`dbt-core` + `dbt-postgres`** | Owns per-source JSONB normalization (`stg_*`), SCD2 versioning (`snapshots`), PostGIS coordinate validation & POI proximity (`int_*`), cross-source deduplication, and `dbt test` circuit breakers. |
| **Acquisition & Evidence Router** | **Python `ingest` + `evidence` (`Provider` protocol)** | Routes acquisition (`custom_http`, `scaledown`, `exa`, `parallel`, `custom_playwright`) and evidence tasks (`extract`, `classify`, `summarize`) across local custom scripts and external APIs, supporting concurrent active-serving and shadow-benchmark runs. |
| **Routing & Hex Indexing** | **Uber `h3` + OSRM / Valhalla** *(geodesic `1.3x` fallback)* | Computes realistic motorbike, car/ride-hailing, and walking travel times between H3 Resolution-9 hexagons (~175 m) without per-request commercial Maps API fees. |
| **Orchestration** | **Dagster** (`dagster` + `dagster-dbt`) | Schedules independent per-source crawls, enforces ScaleDown USD budget caps, orchestrates the two-pass dbt sandwich, and tracks asset freshness and quarantine metrics. |
| **Serving & Decision Engine** | **FastAPI + `kost_compass.decision`** | Queries `marts.fct_active_offers` via PostGIS, attaches live or H3-cached `Route` records to the user's office pin, and runs `compare_offers()` for the user's `Scenario`. |

---

## 4. Batch vs. Live Execution Boundary

A core cost and latency rule of this architecture is **precomputing everything static about a building in dbt, while computing only user-specific office commutes and scenario math at request time**:

| Workload | Where & When | Latency / Cost Target |
|---|---|---|
| Crawling listing pages & unpacking hydration/DOM payloads | Dagster per-source schedule (daily / 12h; respecting per-site crawl delays) | Bounded background batch; $0 |
| Extracting charges, terms, and facilities via Rules + ScaleDown | Dagster evidence asset (runs only on unseen `text_sha256` with missing fields) | Cached <1 ms; new ScaleDown calls async under hard USD cap |
| Verifying pins against *Kelurahan/Kecamatan* polygons (`ST_Contains`) | dbt Pass 2 (`int_locations__validated`) | Batch SQL; $0 |
| Measuring distance from each kost to nearest MRT/LRT/KRL, TransJakarta, gym, mall, minimarket, laundry | dbt Pass 2 (`int_property_surroundings`) against open OSM/GTFS tables | Batch SQL; $0 |
| Filtering rooms near user's office pin + amenity constraints | FastAPI query against `marts.fct_active_offers` (`GiST` index) | **< 15 ms** SQL query |
| Computing commute minutes & fare from candidate rooms to user's office pin | FastAPI via `cache.hex_routes` (H3 Res-9 pair lookup; OSRM/fallback on miss) | **< 10 ms** cached / **< 80 ms** uncached |
| Evaluating stay ledger, promos, deposits, `beyond_stay_idr`, gates & thresholds | Pure Python `kost_compass.decision.compare_offers()` | **< 15 ms** for 150 candidate bundles |

---

## 5. Reliability, Quarantine & Circuit Breakers (Write–Audit–Publish)

Production data never flows directly from a scraper or LLM into user-facing tables:

1. **Scraper failure isolation:** Every website has an independent raw table (`raw.<source>_captures`) and Dagster schedule. If Mamikos blocks requests (`403` / challenge marker) or SewaKost times out, that source's crawl stops cleanly (`StopSource`) while existing active offers from that source remain served with their true `observed_at` age (evaluated honestly by the `freshness` gate).
2. **Row-level quarantine (`marts.fct_quarantined_listings`):** Listings with unparseable prices, mixed synthetic/real markers, or severe contract errors are routed to the quarantine mart with structured error codes rather than crashing the dbt run.
3. **Dataset-level publication circuit breakers (`dbt test`):** Before swapping or updating `marts.fct_active_offers`:
   - **Source retention guard:** Fails the publish step for a source if valid room count drops >50% relative to the prior snapshot (indicating silent HTML/hydration schema drift).
   - **No free-text rent guard:** Asserts 100% of `rent_ordinary` charges originate from structured price-box/hydration claims.
   - **Quarantine spike guard:** Alerts and holds publication if quarantined rows exceed 15% of staged rows.

---

## 6. Privacy, Security & Compliance Guardrails

- **Crawl etiquette & policy enforcement:** All automated requests pass through [`ingest.connector`](../../src/kost_compass/ingest/connector.py) enforcing `HTTPS`-only allowlisted domains, `SourcePolicy` checks, per-source crawl delays (e.g., 10 s on SewaKost), byte/request ceilings, and immediate abort—never bypass—on CAPTCHA or challenge markers (`cf-challenge`, `g-recaptcha`, `h-captcha`).
- **PII redaction:** Free-text descriptions pass through [`ingest.redact`](../../src/kost_compass/ingest/redact.py) before entering `staging` or being transmitted to ScaleDown, masking owner phone numbers, WhatsApp links, email addresses, and bank account numbers.
- **Public vs. private data separation:**
  - **Served to end users (`marts.fct_active_offers`):** Validated building coordinates (`lat`, `lon`, `location_confidence`), structured charges/facilities, precomputed POI/transit distances, canonical listing URLs, and short cited evidence quotes (`raw_quote`).
  - **Restricted to private storage (`R2` private bucket & `raw` / `marts_private`):** Raw HTML captures, full third-party listing prose, raw ScaleDown JSON responses, and reviewer audit logs.
- **Prompt-injection defense:** Listing text flagged by `has_instructions(text)` is blocked from automated ScaleDown execution and flagged `review_required = true`.

---

## 7. Phased Migration Roadmap

| Phase | Scope | Exit Criteria |
|---|---|---|
| **Phase 1 — Warehouse & dbt Foundation** | Stand up PostgreSQL + PostGIS + `dbt-postgres` (`transform/`). Load existing 198 real ads + ScaleDown replay cache + Jakarta admin polygons & OSM/transit POIs. | `dbt build` produces `marts.fct_active_offers` with validated `OfferBundle` parity against existing Python `clean` output. |
| **Phase 2 — Pluggable Acquisition & Source Unpackers** | Refactor `ingest/connectors` into pluggable `AcquisitionBackend` adapters (supporting ScaleDown, Exa/Parallel, and direct custom HTTP/browser scripts) + per-source unpackers feeding `raw.<source>_captures`. | Multi-room buildings unnest cleanly; `fct_benchmark_acquisition` compares coordinate & price-box preservation across acquisition backends. |
| **Phase 3 — Multi-Provider Evidence Router & Shadow Benchmarking** | Unify `ingest.listings` rules, external providers (ScaleDown, Exa, Parallel, LLM summarizers), and custom scripts behind `raw.evidence_runs` + `seed_active_provider_routing` with per-claim span salvage and USD caps. | Second crawl of unchanged listings makes 0 external API calls; shadow providers benchmark cleanly via `kost-compass evaluate` without affecting live offers. |
| **Phase 4 — Live Spatial & Amenity Search** | Add `/api/search` + interactive map UI supporting arbitrary office pins, transit/amenity filters, H3 route caching (OSRM/Valhalla), and `compare_offers()` ranking. | End-to-end office-pin query returns ranked stay-horizon offers with amenity badges in <150 ms p95. |
