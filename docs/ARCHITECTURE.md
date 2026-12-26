# Architecture

One Python package, `kost_compass`. The records and entry points between its parts are fixed in [CONTRACTS.md](CONTRACTS.md).

## Comparison path

```mermaid
flowchart TB
    subgraph inputs["Inputs"]
        offers["offers.jsonl<br/>OfferBundle: charges, claims, routes, text"]
        scenario["scenario JSON<br/>budget, stay, office days, assumptions"]
        upload["JSONL or CSV upload<br/>opt-in local API"]
    end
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
| `contracts` | Records, validation, canonical JSON, digests (standard library only) | all |
| `decision` | Payment ledger, hard gates, sorting, Pareto set, thresholds, sensitivity | `compare`, web, evaluation |
| `ingest` | Local CSV and JSONL import, source policies, redaction, connector interface | web import API, pilot |
| `store` | Versioned offers, reviews, work queue, cached provider results | web, pilot |
| `evidence` | Indonesian rules, span checks, reconciliation, provider adapters, task pipeline | pilot; the web app uses reconciliation |
| `resolution` | Suggested entity matches with reversible review history | library only |
| `evaluation` | Manifest replay, metrics, tables, charts | `evaluate`, pilot |
| `experiments` | The ScaleDown pilot and its provider wire format | run by hand |
| `web` | Local app and JSON endpoints | `demo` |
| `ranking`, `geo`, `jev` | The original `rank` command and Jev client | `rank`, parts of the above |

## Not connected

- Import builds claims from the file's columns. It does not run text extraction, so no pipeline carries extracted claims through to the shortlist.
- Nothing calls entity matching.
- `ingest` has a connector interface with no network transport and no concrete connector.

## Boundaries

- Outbound requests happen only in live provider calls: the pilot's `run` command and the `jev` client. The offline demo makes none.
- Assumptions made on screen live in the page address. Stored offers are not changed.
- The demo binds to `127.0.0.1` and checks the `Host` header. Import and review are off unless [explicitly enabled](DEPLOYMENT.md#import-and-review).
