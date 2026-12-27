# LLD 01: Multi-Source Ingestion, Source Unpackers & Spatial Reference Data

- **Document ID:** `DESIGN-01`
- **Parent HLD:** [00 — Data Platform HLD](00-platform-hld.md)
- **Downstream Consumer:** [02 — Warehouse & dbt LLD](02-warehouse-and-dbt-lld.md)

---

## 1. Design Goal: Decouple `collect` (Pluggable Acquisition) from `unpack` (Structural Extraction)

In the earlier prototype ([`ingest/connectors/adapters.py`](../../src/kost_compass/ingest/connectors/adapters.py)), two issues reduced resilience and vendor flexibility:

1. `run_connector` ran detail parsing *during* HTTP collection—meaning a CSS/JSON structure change could abort collection or lose context.
2. Acquisition was tied either to a single direct-HTTP HTML parser or external ScaleDown scraping calls, without a unified contract for testing or swapping **external web/search APIs** (ScaleDown, **Exa**, **Parallel Search**) against **self-hosted custom scripts** (`requests` HTTP, `Playwright`).

In production, ingestion splits into two strictly separated sub-steps before dbt takes over:

1. **`collect` (Pluggable `AcquisitionBackend` → Object Lake):** Discovers and fetches target listing payloads via a configurable backend (`scaledown_scrape`, `exa`, `parallel`, `custom_http`, `custom_playwright`) within `Bounds` and `SourcePolicy`, writing every raw response to **Cloudflare R2** (or `var/lake/raw/blobs/` locally) keyed by `sha256` alongside latency and USD cost telemetry.
2. **`unpack` (Offline Bytes → `raw.<source>_captures` JSONB):** A source- and format-aware Python unpacker reads the captured bytes (`raw_html`, `hydration_json`, `provider_markdown`, or `provider_json`) and extracts the **raw structured JSON payload + scoped elements** into a PostgreSQL `JSONB` row *without* applying business rules or currency conversions (which belong in dbt `staging`).

---

## 2. Raw Object Lake Layout (Cloudflare R2 / Local Mirror)

Content-addressed blobs guarantee deduplication across repeated crawls and 100% deterministic replay if an unpacker bug is fixed later.

```text
s3://kost-private-lake/
├── raw/
│   ├── blobs/
│   │   └── sha256=<first-2-hex>/<64-hex-sha256>.bin      # Exact HTTP response bytes (gzipped at rest)
│   └── manifests/
│       └── source=<source_id>/date=YYYY-MM-DD/run=<run_id>.jsonl
└── providers/
    └── <provider_name>/
        └── date=YYYY-MM-DD/<replay_key>.json             # Raw provider wire response (scaledown, exa, parallel, etc.)
```

Each manifest entry records:

```json
{
  "capture_id": "cap-mamikos-20261227-00142",
  "run_id": "collect-20261227T040000Z-a1b2c3d4",
  "source_id": "mamikos",
  "acquisition_provider": "custom_http",
  "acquisition_version": "http-1",
  "payload_format": "raw_html",
  "artifact_role": "detail_page",
  "parent_capture_id": "cap-mamikos-20261227-00001",
  "discovery_context": {"card_price_text": "Rp2.150.000", "list_rank": 14},
  "url": "https://mamikos.com/room/kost-...",
  "http_status": 200,
  "content_type": "text/html; charset=utf-8",
  "fetched_at": "2026-12-27T04:03:12Z",
  "fetch_elapsed_ms": 412,
  "acquisition_cost_usd": "0.000000",
  "byte_count": 184320,
  "blob_sha256": "sha256:9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
  "blob_uri": "s3://kost-private-lake/raw/blobs/sha256=9f/9f86d081...bin"
}
```

### Bounded Transport Guardrails (Retained from `ingest.connector`)

- `HTTPS` on port `443` only, restricted to `connector.allowed_domains` (max 3 checked redirects).
- Re-check `SourcePolicy` before every request so disabling a source halts in-flight runs immediately.
- Enforce `min_delay_seconds` (e.g., `10.0` s for SewaKost), `max_requests`, `max_bytes`, and `max_seconds`.
- **Anti-bot / challenge abort:** Any `401`, `403`, `429`, `451`, `cf-mitigated` header, or challenge body token (`cf-challenge`, `g-recaptcha`, `h-captcha`, `challenge-platform`) raises `StopSource('challenge')` immediately. No bypass attempts are ever permitted.

---

## 3. Python Interfaces: `AcquisitionBackend`, `SourceCollector`, and `SourceUnpacker`

Replace the monolithic `GenericHtmlConnector` with pluggable protocols under `src/kost_compass/ingest/connectors/` so you can switch between ScaleDown scraping, Exa (`search_and_contents`), Parallel Search, or 100% self-hosted custom Python scripts per source—or run two backends side-by-side for benchmarking:

```python
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal, Protocol

ArtifactRole = Literal['discovery_page', 'detail_page', 'api_json']
PayloadFormat = Literal['raw_html', 'rendered_dom', 'provider_markdown', 'provider_json']

@dataclass(frozen=True, slots=True)
class AcquiredPayload:
    url: str
    status: int
    body: bytes
    payload_format: PayloadFormat
    acquisition_provider: str           # e.g. 'scaledown', 'exa', 'parallel', 'custom_http', 'custom_playwright'
    acquisition_version: str
    elapsed_ms: int
    cost_usd: Decimal | None = None     # Decimal('0') for self-hosted custom scripts

class AcquisitionBackend(Protocol):
    """Pluggable web discovery & page-fetching backend (external API or local custom script)."""
    provider_id: str
    version: str

    def search_urls(self, query_or_seed_url: str, *, allowed_domains: frozenset[str],
                    bounds: Bounds, cursor: str | None = None) -> tuple[Sequence[str], str | None]: ...

    def fetch_content(self, url: str, *, max_bytes: int) -> AcquiredPayload: ...

@dataclass(frozen=True, slots=True)
class DiscoveredRef:
    url: str
    artifact_role: ArtifactRole = 'detail_page'
    discovery_context: dict[str, Any] | None = None

@dataclass(frozen=True, slots=True)
class DiscoveryBatch:
    refs: tuple[DiscoveredRef, ...]
    next_cursor: str | None

class SourceCollector(Protocol):
    source_id: str
    allowed_domains: frozenset[str]

    def discover(self, cursor: str | None, bounds: Bounds, backend: AcquisitionBackend) -> DiscoveryBatch:
        """Discover detail references via direct pagination or search API backend."""

@dataclass(frozen=True, slots=True)
class UnpackedCapture:
    unpacker_name: str
    unpacker_version: str
    extraction_strategy: Literal['hydration_json', 'json_ld_dom', 'scoped_dom', 'provider_structured']
    extracted_json: dict[str, Any]      # Stored verbatim in raw.<source>_captures.extracted_json
    has_structured_price_box: bool      # Critical metric when evaluating Exa/Parallel markdown vs raw HTML!
    has_coordinate_tokens: bool         # Critical metric when evaluating whether an API stripped <script> pins!
    parse_warnings: tuple[str, ...] = ()

class SourceUnpacker(Protocol):
    source_id: str
    unpacker_version: str

    def unpack(self, payload: bytes, *, url: str, payload_format: PayloadFormat = 'raw_html',
               discovery_context: dict[str, Any] | None = None) -> UnpackedCapture:
        """Pure function: bytes -> raw JSONB dict. Never accesses network or clock."""
```

> [!WARNING]
> **Evaluating Search/Markdown APIs (Exa / Parallel Search / ScaleDown) vs. Direct HTML:** Web-to-markdown APIs often strip `<script>` tags during server-side cleaning. On sites like **Mamikos**, **Rukita**, and **Cove**, stripping `<script>` removes the hydration JSON holding **exact building coordinates (`lat`/`lon`)**, **multi-room variant arrays**, and the **separated price box**. Tracking `has_structured_price_box` and `has_coordinate_tokens` on `UnpackedCapture` lets `marts.fct_benchmark_acquisition` immediately flag if an API backend loses spatial pins or structured prices compared to a custom Python script.

> [!IMPORTANT]
> `SourceUnpacker.unpack()` performs **structural extraction, not business normalization**. It preserves exact raw strings/tokens (including malformed coordinate strings or unparsed `"Rp 1,8 jt / bln"` price-box text) inside `extracted_json` so SQL logic in `dbt staging` can normalize, audit, and re-run without touching the raw blobs again.

---

## 4. Per-Source Extraction Matrix

Based on empirical reconnaissance in [`SOURCES.md`](../SOURCES.md) and [`source-registry.json`](../../research/sources/source-registry.json):

| Source | Strategy | Primary Data Carrier in Page | Multi-Room per URL? | Specific Source Edge Cases Handled |
|---|---|---|---|---|
| **Mamikos** | `hydration_json` | Vue / Nuxt hydration state (`window.__NUXT__` or JSON state script) + card attributes | Yes (building -> room types) | Visual cards are skeletal without JS; extract hydrated room object, separating `price_title_format` / promo price from base monthly recurring rent, plus map `latitude`/`longitude`. |
| **Rukita** | `hydration_json` | Next.js `<script id="__NEXT_DATA__" type="application/json">` | Yes (`1 building -> N room variants`) | Unpack full building JSON + `rooms[]` array so dbt `UNNEST` emits one staging row per room variant with shared building coordinates. |
| **Cove** | `hydration_json` | Directory links + public room-detail JSON payload (`__NEXT_DATA__` / JSON script) | Yes | Capture both advertised promo rate and base monthly price, plus `available_from` date tokens. |
| **Pinhome** | `json_ld_dom` | `<script type="application/ld+json">` + scoped rental price box & spec list | Usually 1 room URL (`/kost/kamar/...`) | Filter discovery strictly to `/kost/kamar/` (exclude building-for-sale routes). Preserve raw `geo.latitude`/`geo.longitude` tokens verbatim even when malformed so dbt flags `malformed_coordinate` instead of guessing. Separate monthly vs. annual (`tahunan`) offers. |
| **Infokost** | `json_ld_dom` | Server-rendered primary result container + detail JSON-LD / DOM spec table | 1 room detail URL (`/listings/...`) | Scope discovery `<a>` extraction to the primary search results list container—explicitly excluding "Recommended / Nearby Kost" footer carousels. Flag high inventory overlap with Rukita for downstream entity resolution. |
| **SewaKost** | `scoped_dom` | Server-rendered pagination + dedicated price widget + owner description container | 1 listing URL | Enforce **10 s minimum crawl delay**. Extract `price_box_raw` separately from `description_raw` (some listings omit `/bulan`). Extract embedded map pin verbatim for downstream PostGIS district-mismatch checks. |
| **Papikost** *(Disabled until route verified)* | `scoped_dom` | Server-rendered cards | 1 listing URL | Keep `production_collection_enabled = false` in active schedules until a Jakarta query route returning non-zero verified inventory is confirmed. |

### Standardized Top-Level Shape of `extracted_json`

While inner vendor sub-trees remain faithful to each site, every unpacker wraps its output in predictable top-level keys so `dbt` macros stay clean:

```json
{
  "page_meta": {"title": "...", "canonical_url": "...", "og_description": "..."},
  "hydration": { "...raw vendor JSON object or null..." },
  "json_ld": [ "...parsed ld+json blocks..." ],
  "dom_blocks": {
    "price_box_raw": "Rp 2.250.000 / bulan",
    "promo_box_raw": "Rp 1.950.000 bulan pertama",
    "spec_items": [{"label": "Tipe Kost", "value": "Putri"}, {"label": "Min. Sewa", "value": "3 Bulan"}],
    "map_pin_raw": {"lat_token": "-6.23812", "lon_token": "106.80144"},
    "description_raw": "Kamar full furnished dekat MRT Blok M..."
  },
  "discovery_context": {"card_price_text": "Rp2.250.000"}
}
```

PII redaction (`ingest.redact.redact_text`) runs on `dom_blocks.description_raw` and hydration description strings **before** writing `stg_<source>__rooms.redacted_text` (or inside the unpacker prior to DB load if raw DB access is shared).

---

## 5. Geospatial Reference Data Ingestion (POIs, Transit & Admin Polygons)

To power amenity filtering and coordinate validation without per-query commercial API costs ([ADR 0002](../decisions/0002-exact-coordinates-and-postgis-spatial-serving.md)), three slow-changing spatial reference datasets are ingested on a **monthly** Dagster schedule into the `raw` schema:

### 5.1 Indonesian Administrative Boundaries (`raw.admin_polygons`)
- **Source:** Official BIG / BPS *Kelurahan* (Level 4) and *Kecamatan* (Level 3) GeoJSON/Shapefile boundaries for Jabodetabek (Jakarta, Bogor, Depok, Tangerang, Bekasi).
- **Purpose:** Verify whether a kost's `(lat, lon)` actually falls inside the district claimed by its listing text (`int_locations__validated`).

### 5.2 Public Transit Nodes (`raw.transit_stops`)
- **Sources:** Official GTFS feeds & curated station coordinates for:
  - **MRT Jakarta** (North–South Line & future phases)
  - **LRT Jabodebek & LRT Jakarta**
  - **KAI Commuter Line (KRL)** Jabodetabek stations
  - **TransJakarta** BRT corridor halts (*halte koridor*) and major feeder stops
- **Key Attributes:** `stop_id`, `network` (`mrt`, `lrt`, `krl`, `transjakarta_brt`), `line_name`, `stop_name`, `geom` (`GEOGRAPHY(Point, 4326)`).

### 5.3 Daily-Needs & Lifestyle POIs (`raw.osm_pois`)
- **Sources:** **Geofabrik Indonesia OpenStreetMap PBF** (filtered to Jabodetabek bounding box via `osmium` / `osm2pgsql`) or **Overture Maps Places** Parquet release filtered by bbox.
- **Normalized Amenity Categories Retained:**

| `amenity_category` | OSM / Overture Tag Mapping | Why Renters Care |
|---|---|---|
| `minimarket` | `shop=convenience` (Indomaret, Alfamart, Lawson, FamilyMart, Circle K) | Daily water, snacks, token top-ups within a 3–5 min walk |
| `supermarket` | `shop=supermarket` (Superindo, Ranch Market, Farmers Market, Transmart) | Weekly groceries |
| `gym` | `leisure=fitness_centre`, `sport=fitness` | Workout access near home or office route |
| `mall` | `shop=mall`, `building=retail` (major named shopping centers) | Dining, errands, cinema, banking |
| `laundry` | `shop=laundry`, `shop=dry_cleaning` | Essential when kost lacks included laundry |
| `food_court_warung` | `amenity IN ('restaurant', 'fast_food', 'cafe', 'food_court')` | Affordable daily meal density within 300 m |
| `healthcare` | `amenity IN ('hospital', 'clinic', 'pharmacy')` | Nearby pharmacy / clinic access |
| `coworking` | `amenity=coworking_space` | Hybrid / WFH workdays |
