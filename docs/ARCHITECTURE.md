# Architecture

> [!NOTE]
> **Current Codebase vs. Target Production Platform:** This document describes the **v0.1 Python package layout** currently running in `src/kost_compass/`. For the target production **PostGIS + R2 + dbt Sandwich + Dagster** data platform and live office-pin spatial search architecture, see the [**Documentation Map**](README.md), [**Platform HLD (`design/00-platform-hld.md`)**](design/00-platform-hld.md), and [**ADRs (`decisions/`)**](decisions/0001-elt-medallion-dbt-sandwich.md).

One Python package, `kost_compass`. The records and entry points between its parts are fixed in [CONTRACTS.md](CONTRACTS.md).

## Comparison path

```mermaid
flowchart TB
    subgraph inputs["Inputs"]
        offers["offers.jsonl<br/>OfferBundle: charges, claims, routes, text"]
        scenario["scenario JSON<br/>budget, stay, travel days, assumptions"]
        upload["JSONL or CSV upload<br/>opt-in local API"]
    end
    ads["collected listing rows<br/>private file"] --> listings["ingest.listings: rules, cited text, travel estimates"]
    listings --> web
    upload --> ingest["ingest: source policy, redaction, dry run"]
    ingest --> store[("store: SQLite file or memory")]
    offers --> compare["cli compare"]
    scenario --> compare
    offers --> store
    store --> web["web: FastAPI, server-rendered screens"]
    scenario --> web
    compare --> decision["decision: ledger, gates, ranking, thresholds"]
    web --> decision
    decision --> result["eligible, unranked, review, excluded"]
```

`decision` is pure: no database, network, file or clock. The command line and the app call the same functions, and the browser script only refetches server-rendered pages.

## Packages

| Package | Role | Used by |
|---|---|---|
| `contracts` | Records, validation, canonical JSON, digests (standard library only), split into `base`, `enums`, `offers`, `scenarios`, `providers`, `store`, `boundary` | all |
| `decision` | Payment ledger, hard gates, sorting, Pareto set, thresholds, sensitivity | `compare`, web, research |
| `ingest` | Collected listing rows (`listings`), local CSV and JSONL import, source policies, redaction, connector interface, concrete `connectors` transport and source adapters | `app`, web import API, pipeline, pilot |
| `pipeline` | Raw capture store, run ledger, source collection, parse and clean stages, immutable snapshots and atomic publication | CLI, app dataset mode |
| `store` | Versioned offers, reviews, work queue, cached provider results | web, pilot |
| `evidence` | Indonesian rules, span checks, reconciliation, provider adapters, task pipeline | pilot; the web app uses reconciliation |
| `resolution` | Suggested entity matches with reversible review history | library only |
| `research` | Evaluation harness, experiments and legacy ranking/Jev clients | `evaluate`, research scripts |
| `web` | App and JSON endpoints | `demo`, `app`, hosted copy |
| `geo` | Straight-line distance shared by listings, matching and research | ingest, decision, resolution, research |

## Collected listings

`kost-compass app` reads one JSON row per ad and turns each into the same `OfferBundle` the demo uses, so the comparison code is shared.

- Rent comes only from the price a site shows in its price box. Electricity, water, deposit, facilities and minimum stay come from the text by rules, each with the characters it was read from.
- An ad without an electricity amount uses one shared estimate, Rp250.000 a month, which the visitor can change.
- Travel counts only when a destination is chosen. Distance is the straight line times 1.3; time and fares follow from it and are marked as estimates.
- For a long list, charts draw only the rooms that lead at some number of travel days, plus the next few.

The connector interface and the `resolution` package cover page collection and joining the same building across sites.

Production data currently flows through `pipeline`: an immutable raw capture is content-addressed under `raw/blobs/` and recorded in a run manifest, `parse` turns it into staged rows without refetching, `clean` validates rows with `bundle_from_row` and writes a deterministic snapshot keyed by dataset digest, and `publish` copies that snapshot under `published/<version>/` then swaps `published/current.json` atomically. The web app reads a published snapshot with `kost-compass app --dataset <data-root>`.

The target production architecture transitions this pipeline to a **Layered ELT + Medallion ("dbt Sandwich")** design—keeping Python at the I/O and AI edges (per-source capture/extraction, Tier 1 rules, gated async ScaleDown enrichment with `verify_span`) and using `dbt` for staging, SCD Type 2 snapshots, reconciliation, entity resolution, circuit-breaker tests, and marts. See [ADR 0001](decisions/0001-elt-medallion-dbt-sandwich.md) for the full design and rationale.

## Integration notes

- Import through the API builds claims from the file's columns. It does not run text extraction, unlike the collected rows above. The model providers in `evidence` do not feed any comparison.
- The nine ads joined for the live app were matched with the `resolution` rules.
- `ingest` defines the bounded connector interface and source policies; `ingest/connectors` provides `RequestsTransport` and configured HTML adapters for Mamikos, Pinhome, Infokost, SewaKost, Rukita, Cove and Papikost.

## Boundaries

- Outbound requests happen in live provider calls, connector fetches and the `jev` client. The offline demo makes none.
- Assumptions made on screen live in the page address. Stored offers are not changed.
- The local commands bind to `127.0.0.1` and check the `Host` header. Import and review are off unless [explicitly enabled](DEPLOYMENT.md#import-and-review).
