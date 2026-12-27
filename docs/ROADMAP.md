# Roadmap

## Done: local release on invented data

- Offline comparison in the command line and an Indonesian app, with evidence, assumptions and export.
- Indonesian rules, provider adapters with cached replay, local import and store, rule-based match suggestions, offline evaluation replay.
- A bounded [ScaleDown and Jev pilot](experiments/scaledown-pilot.md).

## Done: live app on real ads

- 189 rooms from 198 ads on five sites, collected once on 26 December 2026.
- A [public read-only copy](https://kost-compass.vercel.app) without ad texts, contacts or map points.
- Travel made optional, with filters for resident, district and site.

## Pending

Full architectural specifications live in [`docs/design/`](design/00-platform-hld.md) and [`docs/decisions/`](decisions/0001-elt-medallion-dbt-sandwich.md):

1. **PostGIS Warehouse & dbt Medallion foundation ([LLD 02](design/02-warehouse-and-dbt-lld.md)).** Stand up PostgreSQL + PostGIS + `dbt-postgres` (`transform/`): land raw JSONB captures, open GIS reference layers (Jakarta admin polygons, MRT/LRT/KRL/TransJakarta stops, OSM daily-needs POIs), `stg_*__rooms` contracts, `snp_source_rooms` SCD2 history, `ST_Contains` pin validation, and Write–Audit–Publish `dbt test` circuit breakers.
2. **Pluggable acquisition backends & per-source JSONB unpackers ([LLD 01](design/01-ingestion-and-adapters-lld.md)).** Split `collect` (`AcquisitionBackend` supporting ScaleDown, Exa, Parallel Search, and custom local HTTP/browser scripts writing content-addressed R2/local blobs) from per-source unpackers (`hydration_json`, `json_ld_dom`, `scoped_dom`) with coordinate and price-box preservation tracking.
3. **Vendor-agnostic evidence router & shadow benchmarking ([LLD 03 Part A](design/03-enrichment-and-spatial-search-lld.md), [ADR 0003](decisions/0003-gated-scaledown-hybrid-extraction.md)).** Unify local custom rules/scripts and pluggable external providers (`scaledown`, `exa`, `parallel`, LLM summarizers) behind `raw.evidence_runs` + `seeds/active_provider_routing.csv`, add per-claim `verify_span` salvage and per-provider USD caps, and wire shadow runs into `marts.fct_benchmark_*` and `kost-compass evaluate`.
4. **Live office-pin, transit & amenity spatial search ([LLD 03 Part B](design/03-enrichment-and-spatial-search-lld.md), [ADR 0002](decisions/0002-exact-coordinates-and-postgis-spatial-serving.md)).** Serve exact validated building pins (`location_confidence`), precomputed distances to rail/busway/gyms/malls/minimarkets, and H3-cached OSRM/Valhalla commute routes into `kost_compass.decision.compare_offers()` for project/contract stays.
5. **Human labels & measured benchmark.** Build a separate development pool and frozen held-out set on real ads; evaluate Rules, ScaleDown, Jev, and general models plus cross-site entity matching on labeled pairs.
6. **Case study** with real denominators, uncertainty and failures.

Smaller fixes found by the pilot: the missed phrasings in the rules, minimum stay quoted as a length, refusing only the non-literal span of a model answer, and holding back claims from texts with instructions.
