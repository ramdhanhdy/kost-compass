# ADR 0001: Layered ELT + Medallion Architecture ("dbt Sandwich")

- **Status:** Accepted (Target Production Architecture)
- **Date:** 2026-12-27

## Context

Kost Compass is moving from single-shot local experiments to a repeatable, multi-source production pipeline. Three domain constraints drive the pipeline design:

1. **Heterogeneous sources:** Each kost website encodes listings differently—hydration/embedded JSON (`mamikos`, `rukita`, `cove`), JSON-LD with occasional malformed coordinates (`pinhome`), and server-rendered DOM tables (`infokost`, `sewakost`). Some property pages contain multiple room types.
2. **Slow, imperfect AI extraction:** In our real-ad evaluation ([`scaledown-real-ads.md`](../experiments/scaledown-real-ads.md)), ScaleDown had a ~25 s median latency, timed out/failed on 33 of 429 requests, returned 26 invalid spans, and answered unstated fields (such as silent electricity and general-wording vacancy). However, it caught real rule gaps and errors in 33 of 189 rooms.
3. **Strict auditability:** Every displayed cost, term, and facility must trace back to an exact structured field or verified Unicode character span (`verify_span`) inside an immutable `OfferBundle` ([`CONTRACTS.md`](../CONTRACTS.md)). Ordinary rent must never come from free text.

## Decision

Adopt a **Modern ELT + Medallion (Bronze / Silver / Gold) architecture** using the **"dbt Sandwich" pattern**—keeping Python strictly at the I/O and AI edges, and keeping `dbt` pure, set-based, and deterministic in the middle.

```mermaid
flowchart LR
    subgraph Lake["Data Lake (Bronze Files)"]
        blobs["raw/blobs/<sha256><br/>Immutable HTTP bytes"]
    end

    subgraph RawDB["raw schema (Append-Only)"]
        raw_src["raw.<source>_captures<br/>JSONB payload + metadata"]
        raw_claims["raw.extracted_claims<br/>Keyed by text_sha256"]
    end

    subgraph DBT1["dbt Pass 1: Staging"]
        stg["stg_<source>__rooms<br/>Uniform room rows"]
        queue["int_enrichment_queue<br/>Unseen text_sha256 with gaps"]
    end

    subgraph Worker["Python Evidence Worker"]
        enrich["Tier 1: Rules (sync)<br/>Tier 2: Gated ScaleDown (async)<br/>+ verify_span()"]
    end

    subgraph DBT2["dbt Pass 2: Snapshots, Core & Marts"]
        snap["snp_source_rooms<br/>(SCD Type 2 history)"]
        core["int_claims__reconciled<br/>int_properties__resolved"]
        marts["marts.fct_active_offers<br/>marts.fct_quarantined_listings<br/>marts.fct_extractor_disagreements"]
    end

    blobs -. "blob_uri + sha256" .-> raw_src
    raw_src --> stg --> queue
    queue --> enrich --> raw_claims
    stg --> snap --> core
    raw_claims --> core --> marts
```

### Layer responsibilities

| Layer | Owner | Responsibility |
|---|---|---|
| **Bronze — Data Lake (`raw/blobs/`)** | Python (`collect`) | Store immutable HTTP response bodies tagged with `artifact_role` (`discovery_page`, `detail_page`, `api_json`). Never fail collection on detail-parse errors. |
| **Bronze — `raw.<source>_captures`** | Python (`parse` / extract) | Thin per-source extractor emits raw JSON payloads (hydration JSON, JSON-LD, price box, separated `body_text`) without business rules. |
| **Silver Entry — `stg_<source>__rooms`** | dbt | Per-source SQL models unnest multi-room pages, validate/quarantine malformed coordinates, normalize billing periods, and compute `text_sha256`. |
| **Evidence Extraction — `raw.evidence_runs`, `raw.extracted_claims`, `raw.extracted_summaries`** | Python (`evidence`) | Reads `int_enrichment_queue`. Routes tasks (`extract`, `classify`, `summarize`) through a pluggable provider router: **Tier 1** deterministic rules/custom local scripts (sync, 100%) + **Tier 2** configurable external or custom providers (`scaledown`, `exa`, `parallel`, general LLMs, or custom Python extractors) for cache-miss gaps when `has_instructions()` is false. Validates spans per-claim (`verify_span` + amount check). Supports **Shadow / Benchmark Mode** alongside **Active Serving** via `seed_active_provider_routing`. |
| **Silver Core — `snapshots` & `intermediate`** | dbt | `dbt snapshot` tracks SCD Type 2 price/term changes (`valid_from` / `valid_to`). `int_claims__reconciled` preserves conflicts (`status = 'conflicting'`) instead of silently overwriting them. `int_properties__resolved` deduplicates buildings across sites. |
| **Gold — `marts` & `dbt test`** | dbt | Write–Audit–Publish circuit breakers (`assert_source_retention_threshold`, `assert_no_free_text_rent`, enforced model contracts). Produces serving marts (filtering strictly to `seed_active_provider_routing`), quarantine rows, rule-gap analytics (`fct_extractor_disagreements`), and multi-provider bake-off marts (`fct_benchmark_acquisition`, `fct_benchmark_providers`). |

### Selected engine and orchestration stack

- **Object Store / Raw Blob Lake:** **Cloudflare R2** (S3-compatible; local `var/lake/` mirror in development) for immutable HTTP captures and raw provider artifacts.
- **Warehouse & Live Spatial Store:** **PostgreSQL + `PostGIS` + `dbt-postgres`** as the unified analytical warehouse and low-latency spatial serving store (see [ADR 0002](0002-exact-coordinates-and-postgis-spatial-serving.md), which supersedes static coordinate-free snapshot serving). `DuckDB + dbt-duckdb` remains supported for offline local CI or zero-server Parquet prototyping.
- **Orchestrator:** **Dagster** (`dagster` + `dagster-dbt`) to model per-source Python crawlers, dbt layers, and the gated ScaleDown worker ([ADR 0003](0003-gated-scaledown-hybrid-extraction.md)) as one unified asset lineage graph.
- **Detailed Blueprints:** See [`docs/design/00-platform-hld.md`](../design/00-platform-hld.md) and the companion LLDs (`01`–`03`).

## Alternatives Considered

| Alternative | Reason Rejected |
|---|---|
| **Pure ETL monolith (Python script)** | High blast radius: one DOM change or LLM timeout breaks the run, and fixing a parsing bug forces re-crawling or re-paying for API calls. |
| **Event-driven / streaming (Kafka, Flink, Lambda/Kappa)** | Kost listings change daily/weekly (and sources enforce crawl delays such as 10 s); streaming adds operational complexity with no benefit over bounded batch runs. |
| **OLTP-first direct `UPSERT` to app DB** | Overwrites historical prices/terms and lets a broken scrape immediately corrupt live user-facing data with no quarantine buffer. |
| **Pure Data Lake without dbt** | Turns into a "data swamp" where each consumer re-implements deduplication, null handling, and schema validation. |

## Consequences

- **Positive:** Safe replayability (re-run SQL or parsers from saved raw bytes with zero network/LLM cost), isolated per-source refresh schedules, built-in SCD2 history, and automatic promotion of new Indonesian phrasings from `fct_extractor_disagreements` into Tier 1 rules.
- **Trade-off:** Introduces a two-pass dbt orchestration step (`staging` → Python evidence worker → `snapshots`/`intermediate`/`marts`) and requires maintaining per-source parser plugins and `stg_*` models.
- **Current transition state:** The repository currently implements the local file-backed pipeline (`src/kost_compass/pipeline/`: `collect` → `parse` → `clean` → atomic `publish` with `pipeline.sqlite`). Migrating to the full dbt Sandwich proceeds in three steps: (1) split `collect` from per-source `parse` plugins, (2) introduce multi-source `assemble` + pre-publish health gates, and (3) unify `ingest.listings` rules with the `evidence` claim/ScaleDown queue backed by `raw.extracted_claims`.
