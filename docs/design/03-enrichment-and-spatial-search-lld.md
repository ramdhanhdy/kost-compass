# LLD 03: Pluggable Evidence Router, Shadow Benchmarking & Live Office-Pin Spatial Search

- **Document ID:** `DESIGN-03`
- **Parent HLD:** [00 — Data Platform HLD](00-platform-hld.md)
- **Warehouse Contract:** [02 — Warehouse & dbt LLD](02-warehouse-and-dbt-lld.md)
- **Related Decisions:** [ADR 0002](../decisions/0002-exact-coordinates-and-postgis-spatial-serving.md), [ADR 0003](../decisions/0003-gated-scaledown-hybrid-extraction.md)

---

## Part A: Vendor-Agnostic Two-Tier Evidence Router & Shadow Benchmarking

### 1. Worker Role in the "dbt Sandwich"

After **dbt Pass 1** materializes `stg_<source>__rooms` and `int_rooms__latest_per_source`, the Python Evidence Router processes any `text_sha256` (or claim packet for `summarize`) not yet cached in `raw.evidence_runs` for the configured **active** and **shadow/benchmark** providers.

Every provider—whether an external service (`ScaleDownProvider`, `ExaProvider`, `ParallelProvider`, `GeneralLLMProvider`) or a **$0 self-hosted custom Python script** (`RulesProvider`, custom regex/AST/NER scripts, template summarizers with `endpoint = None` and `delivery = 'local'`)—implements the exact same frozen [`Provider`](../../src/kost_compass/contracts/providers.py) protocol (`info(task) -> ProviderInfo`, `run(request) -> EvidenceResult`).

```mermaid
flowchart TD
    q["Query int_enrichment_queue<br/>(distinct text_sha256 + redacted_text)"] --> r["Tier 1: Local Custom Rules/Scripts (Sync, $0)<br/>Run deterministic extract/classify/template-summary<br/>on 100% of uncached inputs"]
    r --> w1["Write EvidenceResult to raw.evidence_runs<br/>+ verified claims/summaries"]
    w1 --> gate{"Needs Tier 2 or Shadow Benchmark?<br/>1. High-impact gap (or shadow benchmark sample)<br/>2. len(body_text) >= 80 & has_instructions == False<br/>3. replay_key not in raw.evidence_runs<br/>4. Provider USD spend < provider_budget_cap"}
    gate -- "No" --> done["Ready for dbt Pass 2"]
    gate -- "Yes" --> disp["Dispatch per-task/per-field Provider Router<br/>(Active: e.g. ScaleDown / Exa / Parallel / Custom<br/>+ Optional Shadow Benchmark Providers)"]
    disp --> salv["Per-Claim & Summary Verification Gate<br/>verify_span() + span_amounts() / check_summary()<br/>+ confidence floor check"]
    salv --> w2["Insert run envelope into raw.evidence_runs<br/>+ claims/summaries + archive wire JSON to R2"]
    w2 --> done
```

### 2. Per-Task & Per-Field Routing Matrix

Routing is declarative (`provider_routing.toml` mirrored to `seeds/active_provider_routing.csv`), allowing you to mix providers across tasks or graduate individual fields completely to a custom local script (`tier_2 = "none"`):

| Task / Field | Tier 1 (Local Custom Script, $0) | Tier 2 (Pluggable Active Provider) | Optional Shadow Providers | Admission & Verification Rule (Applies to ALL Providers) |
|---|---|---|---|---|
| `extract`: `rent_ordinary`, `rent_promo` | Not extracted from prose (structured price box only) | **`none` (Blocked)** | `none` | Blocked—free text mixes guest/daily/other-room prices |
| `extract` / `classify`: `electricity_billing` | `RulesProvider` (`_ELECTRICITY_IN`/`_OUT`) | `scaledown`, `exa`, `parallel`, or `custom_v2` (gap-only) | Any candidate provider | Literal `verify_span()` match **or** `classify` confidence `>= min_confidence` (`0.90`) with cited phrase |
| `extract`: `deposit` | `RulesProvider` (`_DEPOSIT*`) | Configurable Tier 2 (gap-only) | Any candidate provider | Must pass `verify_span()` **and** `span_amounts()` IDR check (or explicit zero-owed keyword) |
| `extract`: `minimum_commitment` | `RulesProvider` (`_MINIMUM`) | Configurable Tier 2 (gap-only) | Any candidate provider | Cited quote must contain both number and unit (`bulan`/`bln`/`tahun`) |
| `extract` / `classify`: `private_bathroom` | `RulesProvider` (bathroom patterns) | Configurable Tier 2 (gap-only) | Any candidate provider | Literal `verify_span()` match **or** `classify` confidence `>= 0.90` with cited phrase |
| `extract`: `water_billing`, `facilities` | `RulesProvider` (`_WATER_IN`, `_FACILITIES`) | Piggybacked when Tier 2 is triggered above (or `none`) | Any candidate provider | Must pass `verify_span()` |
| `extract` / `classify`: `availability` | `RulesProvider` (`_FULL`/`_VACANT`) | **`classify` disabled**; `extract` allowed only with room noun | Any candidate provider | Quote must contain explicit room noun (`kamar`/`slot`/`unit`) to prevent *"Tersedia ruang jemur"* false positives |
| `summarize`: room claim summary | Deterministic Indonesian template (`from_template = True`) | Optional LLM summarizer (reads verified `Claim` packet, **never** raw ad prose) | Candidate LLM / script | Must pass [`check_summary()`](../../src/kost_compass/evidence/reconcile.py): cites only given `claim_ids` and states zero unsupported IDR numbers |

### 3. Per-Claim Salvage (Fixing Whole-Batch Rejection)

Previously, [`check_claims`](../../src/kost_compass/evidence/reconcile.py) rejected an entire `EvidenceResult` if one claim failed `verify_span()` or `span_amounts()`. Verification returns a **partitioned result**:

```python
@dataclass(frozen=True, slots=True)
class PartitionedClaims:
    accepted: tuple[Claim, ...]
    rejected: tuple[tuple[Claim, ErrorCategory, str], ...]

def partition_claims(claims: Sequence[Claim], request: TaskRequest) -> PartitionedClaims:
    """Validate each claim independently so one bad provider span never discards valid siblings."""
```

- The task execution envelope is written once to `raw.evidence_runs` under `replay_key`, and both `accepted` (`span_verified = TRUE`) and `rejected` (`span_verified = FALSE`, `rejection_code = category.value`) claims are written to `raw.extracted_claims`.
- Recording rejected outputs under `replay_key` ensures the router **never re-pays an external provider** on subsequent crawls for the same unanchorable answer on unchanged text.

### 4. Per-Provider Concurrency & Budget Controls

External providers have different rate limits, latencies, and billing models (e.g., ScaleDown ~25 s median latency vs. Exa/Parallel search-extract endpoints vs. instant local scripts):

- **Per-Provider Worker Pools & Caps:** Configure `max_concurrency`, `timeout_seconds`, `max_usd_per_run`, and `max_usd_daily` independently per `provider_id`. Local custom scripts (`delivery = 'local'`) bypass network semaphores and run at full CPU concurrency with `$0` cost.
- **Graceful Degradation:** When an external provider hits its USD cap or suffers an outage, Tier 1 local results still flow straight through to `dbt Pass 2`; unresolved gaps remain `unknown` and are handled transparently by `decision`'s budget-threshold engine.

### 5. Two-Level Benchmarking Workflow (ScaleDown vs. Exa vs. Parallel vs. Custom Scripts)

Once sufficient real listings are collected, you can run rigorous bake-offs at **two distinct levels** without disturbing live production offers:

1. **Level 1 — Acquisition / Scraping Bake-Off (`marts.fct_benchmark_acquisition`):**
   - Run candidate `AcquisitionBackend` implementations (e.g., `scaledown`, `exa`, `parallel`, `custom_http`) with `is_shadow_benchmark = TRUE` against the same target region/queries.
   - Compare valid rooms discovered, `%` preserving structured price boxes (`has_structured_price_box`), `%` preserving valid PostGIS coordinates (`verified_point`), failure rate, `p50`/`p95` latency, and **`USD / 1,000 valid rooms`**.
2. **Level 2 — Extraction, Classification & Summarization Bake-Off (`kost-compass evaluate`):**
   - Sample a frozen, grouped evaluation set of real `RedactedText` records (`Split.DEVELOPMENT` and held-out `Split.TEST`, grouped by building to prevent leakage) and annotate human gold labels.
   - Run any number of providers (`rules`, `scaledown`, `exa`, `parallel`, `custom_script_v2`) against those `text_sha256` inputs in shadow mode.
   - Export stored `EvidenceResult` rows from `raw.evidence_runs` as `ReplayRow` JSONL and run [`kost-compass evaluate --offline`](../../src/kost_compass/research/evaluation/evidence.py) to produce:
     - **Paired accuracy & span F1 differences** with grouped bootstrap 95% confidence intervals and exact McNemar p-values (`paired_differences.csv`).
     - **Hallucination / false-assertion rates** on unstated fields (`extraction_fields.csv`) and blinded summary support/recall (`summary_checks.csv`).
     - **Operational efficiency** (`p50_ms`, `p95_ms`, `valid_per_minute`, and `cost_per_1000_valid` in `operations.csv`).
   - Only promote a provider (or retire a paid API in favor of your custom local script!) into `seeds/active_provider_routing.csv` once its held-out `Split.TEST` confidence interval and cost-per-1,000-valid justify the switch.

---

## Part B: Live Office-Pin, Transit & Amenity Spatial Search

### 6. End-to-End Request Flow (< 150 ms p95)

When a renter on a new contract opens Kost Compass, enters their office or client location, sets their contract duration (`stay_months = 3`, `office_days_per_month = 20`), and toggles lifestyle filters (e.g., *"MRT within 800 m"*, *"Gym within 1 km"*):

```mermaid
sequenceDiagram
    actor User as Renter (Browser Map UI)
    participant API as FastAPI (/api/search)
    participant PG as PostGIS (marts + cache)
    participant Router as OSRM / Valhalla (Local OSM)
    participant Dec as kost_compass.decision

    User->>API: POST /api/search (office_lat, office_lon, filters, scenario)
    API->>API: Compute dest_h3 = h3.latlng_to_cell(office_lat, office_lon, 9)
    API->>PG: 1. Spatial + Amenity Candidate Query (GiST ST_DWithin + SQL filters)<br/>+ LEFT JOIN cache.hex_routes ON (offer.h3_res9_index, dest_h3, mode)
    PG-->>API: Top N candidate rows (offer_bundle_base + amenity metrics + cached routes)
    alt Cache misses exist (uncached H3 pairs)
        API->>Router: 2. Batch table request for unique missing H3 centroids -> office pin
        Router-->>API: Travel durations (s) & road distances (m)
        API->>PG: Async UPSERT new pairs into cache.hex_routes
    end
    API->>API: 3. Attach dynamic Route(destination_id='user-office', ...) to each OfferBundle
    API->>Dec: 4. compare_offers(bundles, scenario)
    Dec-->>API: ComparisonResult (eligible, review with thresholds, excluded, Pareto)
    API-->>User: Ranked offers + stay cashflow + map GeoJSON pins + surrounding amenities
```

### 7. FastAPI Spatial Search Contract (`POST /api/search`)

#### Request Payload

```json
{
  "destination": {
    "label": "Pacific Century Place SCBD",
    "lat": -6.22541,
    "lon": 106.80962,
    "modes": ["ride_hailing", "motorcycle", "public_transit_walk"]
  },
  "spatial_filters": {
    "max_search_radius_m": 10000,
    "include_unpinned_in_districts": ["Kebayoran Baru", "Setiabudi"],
    "gender_policy": ["putra", "campur"],
    "max_rail_distance_m": 1000,
    "max_brt_distance_m": null,
    "max_gym_distance_m": 1200,
    "max_minimarket_distance_m": 500,
    "max_mall_distance_m": null
  },
  "scenario": {
    "scenario_id": "contract-3mo-scbd",
    "stay_months": 3,
    "office_days_per_month": 20,
    "recurring_budget_idr": 3500000,
    "move_in_limit_idr": 5000000,
    "max_roundtrip_minutes": 50,
    "must_have": ["air_conditioning", "private_bathroom", "internet"],
    "objective": "horizon_average"
  }
}
```

*(When `destination` is `null`, the endpoint skips radius/route steps and evaluates area-filtered offers with zero travel cost, preserving optional-travel mode.)*

### 8. PostGIS Candidate Query Plan

```sql
WITH office AS (
    SELECT ST_SetSRID(ST_MakePoint(:office_lon, :office_lat), 4326)::geography AS geom
)
SELECT
    o.offer_id,
    o.lat,
    o.lon,
    o.h3_res9_index,
    o.location_confidence,
    ROUND((ST_Distance(o.serving_geom, office.geom) / 1000.0)::numeric, 2) AS straight_line_km,
    o.nearest_rail_stop_name,
    o.nearest_rail_network,
    o.nearest_rail_distance_m,
    o.nearest_brt_stop_name,
    o.nearest_brt_distance_m,
    o.nearest_gym_name,
    o.nearest_gym_m,
    o.nearest_minimarket_m,
    o.nearest_mall_name,
    o.nearest_mall_m,
    o.offer_bundle_base,
    hr.outbound_minutes,
    hr.return_minutes,
    hr.road_distance_km,
    hr.route_source
FROM marts.fct_active_offers AS o
CROSS JOIN office
LEFT JOIN cache.hex_routes AS hr
    ON hr.origin_h3 = o.h3_res9_index
   AND hr.dest_h3 = :dest_h3
   AND hr.mode = :primary_mode
WHERE (
        (o.serving_geom IS NOT NULL AND ST_DWithin(o.serving_geom, office.geom, :max_search_radius_m))
        OR (o.serving_geom IS NULL AND o.kecamatan_name = ANY(:include_unpinned_districts))
      )
  AND (:gender_filter IS NULL OR o.gender_policy = ANY(:gender_filter))
  AND (:max_rail_m IS NULL OR o.nearest_rail_distance_m <= :max_rail_m)
  AND (:max_brt_m IS NULL OR o.nearest_brt_distance_m <= :max_brt_m)
  AND (:max_gym_m IS NULL OR o.nearest_gym_m <= :max_gym_m)
  AND (:max_minimarket_m IS NULL OR o.nearest_minimarket_m <= :max_minimarket_m)
  AND (:max_mall_m IS NULL OR o.nearest_mall_m <= :max_mall_m)
ORDER BY o.serving_geom <-> office.geom NULLS LAST
LIMIT 250;
```

### 9. H3 Hexagon Route Cache & Commute Fare Model

Computing point-to-point road routing for 250 buildings on every keystroke would be wasteful; snapping coordinates to **Uber H3 Resolution 9** (~175 m edge length, ~0.10 km² area) collapses nearby kosts on the same block and coworkers searching the same office tower into a tiny, reusable cache table:

```sql
CREATE TABLE IF NOT EXISTS cache.hex_routes (
    origin_h3           TEXT NOT NULL,
    dest_h3             TEXT NOT NULL,
    mode                TEXT NOT NULL CHECK (mode IN ('ride_hailing', 'motorcycle', 'car', 'walking')),
    road_distance_km    NUMERIC(6,2) NOT NULL,
    outbound_minutes    INTEGER NOT NULL,
    return_minutes      INTEGER NOT NULL,
    route_source        TEXT NOT NULL,      -- 'osrm-id-v1' | 'valhalla-id-v1' | 'geodesic-1.3x-fallback'
    computed_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (origin_h3, dest_h3, mode)
);
```

- **Tier A Routing (Production target):** Local containerized **OSRM** or **Valhalla** loaded with the Jabodetabek OpenStreetMap road extract. One `/table/v1/` matrix call resolves 100 uncached H3 pairs in ~15–30 ms, accounting for river crossings, toll/arterial barriers, and one-way streets. Apply peak-hour congestion multipliers per mode (`1.35x` motorcycle, `1.75x` ride-hailing/car) so free-flow OSM speeds don't underestimate Jakarta rush hour.
- **Tier B Routing (Zero-infra fallback):** When OSRM/Valhalla is offline (local dev / CI), compute `road_distance_km = straight_line_km * 1.3`, `minutes = ceil(5 + road_distance_km * 3)` and mark `quality = 'user_estimate'` and `route_source = 'geodesic-1.3x-fallback'`—preserving 100% offline capability.
- **Fare Conversion:** Map `road_distance_km` to IDR per leg using configurable tariff schedules (e.g., GoRide/GrabBike floor & per-km brackets for `ride_hailing`; fuel + parking estimate for personal `motorcycle`), build a valid [`Route`](../CONTRACTS.md) dataclass, attach it via `dataclasses.replace(bundle, routes=(..., dynamic_route))`, and execute `compare_offers()`.
