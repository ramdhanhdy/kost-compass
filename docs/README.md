# Kost Compass Documentation Map

## 1. Production Architecture Blueprint (`design/` & `decisions/`)

Start here when building or extending the multi-source pipeline, dbt models, pluggable provider router, or PostGIS spatial search:

| Document | Scope |
|---|---|
| [**00 — Data Platform High-Level Design (HLD)**](design/00-platform-hld.md) | End-to-end system context ("dbt Sandwich"), R2 + PostGIS + dbt + Dagster + FastAPI stack, batch vs. live boundaries, WAP circuit breakers, and phased rollout. |
| [**01 — Ingestion & Source Adapters LLD**](design/01-ingestion-and-adapters-lld.md) | Pluggable `AcquisitionBackend` (`scaledown`, `exa`, `parallel`, or custom HTTP/browser scripts) + R2 blobs vs. per-source JSONB unpackers, plus OSM POI, GTFS transit, and admin polygon ingestion. |
| [**02 — PostGIS Warehouse & dbt LLD**](design/02-warehouse-and-dbt-lld.md) | Exact PostGIS schemas (`raw`, `staging`, `snapshots`, `intermediate`, `marts`, `cache`), open provider tables (`raw.evidence_runs`), active-vs-shadow provider routing, spatial validation/POI joins, and benchmark marts. |
| [**03 — Pluggable Evidence, Benchmarking & Spatial Search LLD**](design/03-enrichment-and-spatial-search-lld.md) | Vendor-agnostic Tier 1/Tier 2 evidence router (`extract`, `classify`, `summarize`), SQL-native shadow benchmarking, and live `/api/search` office-pin + H3 route caching. |
| [**04 — Implementation Plan**](design/04-implementation-plan.md) | Clean-break execution plan across Phases 0–4. |
| [**ADR 0001 — ELT + Medallion ("dbt Sandwich")**](decisions/0001-elt-medallion-dbt-sandwich.md) | Why Python stays at the I/O and AI edges while `dbt` owns pure relational/spatial transformations. |
| [**ADR 0002 — Validated Exact Coordinates & PostGIS**](decisions/0002-exact-coordinates-and-postgis-spatial-serving.md) | Retaining validated exact building coordinates for arbitrary user office pins and transit/amenity proximity search while keeping PII redacted. |
| [**ADR 0003 — Vendor-Agnostic Routing & Shadow Benchmarking**](decisions/0003-gated-scaledown-hybrid-extraction.md) | Decoupling acquisition and evidence tasks across local custom scripts and external APIs (ScaleDown, Exa, Parallel, LLMs) with isolated active-serving vs. shadow-benchmark routing. |

---

## 2. Core Engineering & Domain Reference

- [**CONTRACTS.md**](CONTRACTS.md) — Validated domain records (`OfferBundle`, `Claim`, `Scenario`, pure `kost_compass.decision` entry points, `Provider`, `Store`).
- [**ARCHITECTURE.md**](ARCHITECTURE.md) — Package layout (`contracts`, `decision`, `ingest`, `evidence`, `warehouse`, `routing`, `resolution`, `store`, `web`).
- [**SOURCES.md**](SOURCES.md) — Field reconnaissance and extraction notes across Mamikos, Rukita, Cove, Pinhome, Infokost, SewaKost, and Papikost.
- [**DEPLOYMENT.md**](DEPLOYMENT.md) — Running the local demo/app, environment variables, and operational setup.
- [**ROADMAP.md**](ROADMAP.md) — Product and engineering milestones.
- [**WALKTHROUGH.md**](WALKTHROUGH.md) — Visual walkthrough of the Bahasa Indonesia web UI screens.
