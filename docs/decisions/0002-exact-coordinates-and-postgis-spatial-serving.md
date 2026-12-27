# ADR 0002: Retain Validated Exact Coordinates and Adopt PostGIS Spatial Serving

- **Status:** Accepted (Supersedes static coordinate-stripping publication policy in v0.1 [`DEPLOYMENT.md`](../DEPLOYMENT.md))
- **Date:** 2026-12-27

## Context

In the initial Release A public prototype, [`ingest.listings.shareable`](../../src/kost_compass/ingest/listings.py) stripped `lat` and `lon` from published rows and precomputed straight-line distances to ten hardcoded South Jakarta landmarks (`SCBD`, `Sudirman`, `UI`, etc.). That boundary was chosen as a conservative precaution for a static read-only Vercel demo.

However, the core production use case of Kost Compass requires **arbitrary user-entered destinations and local surroundings**:

1. **Time-boxed project / on-site contracts:** A renter starting a 3- or 6-month contract needs to enter *their actual office or client site* on an interactive map and immediately rank nearby rooms by total stay cost (`stay_months`, `due_at_signing_idr`, `beyond_stay_idr`) plus realistic commute cost and time.
2. **Transit and daily-needs proximity:** Renters filter not just by room facilities (AC, private bathroom), but by walking distance to rail/BRT transit (MRT, LRT, KRL Commuter Line, TransJakarta) and daily amenities (gyms, minimarkets/supermarkets, laundry, shopping malls).
3. **Source coordinate defects:** Reconnaissance ([`SOURCES.md`](../SOURCES.md)) showed malformed JSON-LD coordinate tokens on Pinhome and out-of-district pins on SewaKost. Coordinates cannot be trusted blindly, nor discarded wholesale—they must be validated against administrative boundaries and tagged with explicit precision/confidence.

Static JSONL snapshots without coordinates cannot support arbitrary spatial radius queries, KNN point-of-interest joins, or polygon containment checks.

## Decision

1. **Retain exact, validated coordinates in Gold serving marts:**
   - Store validated property locations as `GEOGRAPHY(Point, 4326)` with `GiST` spatial indexes in **PostgreSQL + PostGIS** (`dbt-postgres`).
   - Every served location carries a `location_confidence` classification (`verified_point`, `border_buffer`, `district_mismatch`, `district_centroid_only`, or `missing`) computed in dbt via `ST_Contains` against official Indonesian *Kelurahan/Kecamatan* polygons.
   - Offers with `district_mismatch` or `missing` coordinates remain visible in district browse/review views with explicit flags, never silently mixed into tight proximity guarantees.

2. **Split geospatial computation into Offline Precomputation (dbt) vs. Live Query (FastAPI + PostGIS):**
   - **Precomputed offline in dbt:** Static building surroundings—distances and nearest names for rail transit (MRT/LRT/KRL), TransJakarta halts, gyms, minimarkets/supermarkets, malls, and laundry—using bulk open GIS datasets (**OpenStreetMap / Overture Maps** and **Jakarta GTFS/transit stops**). Zero third-party Places API calls occur on user searches.
   - **Computed live at search time:** Candidate filtering via PostGIS `ST_DWithin` around the user's office pin, followed by **H3 Resolution-9 hexagon-cached** commute routing (OSRM/Valhalla road/foot network, with `1.3x` geodesic fallback) injected dynamically as `Route` records into `kost_compass.decision.compare_offers()`.

3. **Updated Privacy and Content Redaction Boundary:**
   - **Kept public in serving marts:** Validated building coordinates (`lat`, `lon`), structured charges/terms/facilities, precomputed amenity distances, canonical source URLs, and short cited text spans (`raw_quote`).
   - **Kept redacted / private:** Owner personal contact numbers, WhatsApp links, and bank numbers (redacted via `ingest.redact`); raw HTML captures and full unredacted third-party listing prose stay exclusively in private storage (`Cloudflare R2` private bucket and restricted `raw` / `marts_private` schemas).

## Alternatives Considered

| Alternative | Reason Rejected |
|---|---|
| **Keep static `shareable` JSONL with precomputed landmarks** | Cannot answer arbitrary user office pins, interactive map viewports, or custom amenity filters. |
| **Call Google Maps Places & Routes APIs live per search** | Prohibitive per-request cost when scoring 50–150 candidate rooms across multiple amenity categories. |
| **DuckDB-only serving without PostGIS** | Great for batch analytics, but lacks concurrent multi-client indexed spatial OLTP serving and shared operational route/override caching. |

## Consequences

- **Positive:** Unlocks interactive map pin search, transit/amenity filtering at <10 ms SQL latency, automated detection of misplaced landlord pins, and $0 marginal POI lookup cost, while keeping [`kost_compass.decision`](../CONTRACTS.md) pure and unchanged.
- **Trade-off:** Requires running a managed or hosted PostgreSQL + PostGIS instance (e.g., Supabase, Neon, or RDS) for live search rather than serving a static JSON file from a serverless function bundle, plus periodic refresh jobs for OSM/transit reference tables.
