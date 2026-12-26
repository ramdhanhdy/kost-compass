# Architecture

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
| `contracts` | Records, validation, canonical JSON, digests (standard library only) | all |
| `decision` | Payment ledger, hard gates, sorting, Pareto set, thresholds, sensitivity | `compare`, web, evaluation |
| `ingest` | Collected listing rows (`listings`), local CSV and JSONL import, source policies, redaction, connector interface | `app`, web import API, pilot |
| `store` | Versioned offers, reviews, work queue, cached provider results | web, pilot |
| `evidence` | Indonesian rules, span checks, reconciliation, provider adapters, task pipeline | pilot; the web app uses reconciliation |
| `resolution` | Suggested entity matches with reversible review history | library only |
| `evaluation` | Manifest replay, metrics, tables, charts | `evaluate`, pilot |
| `experiments` | The ScaleDown pilot and its provider wire format | run by hand |
| `web` | App and JSON endpoints | `demo`, `app`, hosted copy |
| `ranking`, `geo`, `jev` | The original `rank` command and Jev client | `rank`, parts of the above |

## Collected listings

`kost-compass app` reads one JSON row per ad and turns each into the same `OfferBundle` the demo uses, so the comparison code is shared.

- Rent comes only from the price a site shows in its price box. Electricity, water, deposit, facilities and minimum stay come from the text by rules, each with the characters it was read from.
- An ad without an electricity amount uses one shared estimate, Rp250.000 a month, which the visitor can change.
- Travel counts only when a destination is chosen. Distance is the straight line times 1.3; time and fares follow from it and are marked as estimates.
- For a long list, charts draw only the rooms that lead at some number of travel days, plus the next few.

Collecting the pages and joining the same building across sites happened outside this package. Those scripts are not published.

## Not connected

- Import through the API builds claims from the file's columns. It does not run text extraction, unlike the collected rows above. The model providers in `evidence` do not feed any comparison.
- Nothing calls the `resolution` matching. The nine ads joined for the live app were matched by a separate script.
- `ingest` has a connector interface with no network transport and no concrete connector.

## Boundaries

- Outbound requests happen only in live provider calls: the pilot's `run` command and the `jev` client. The offline demo makes none.
- Assumptions made on screen live in the page address. Stored offers are not changed.
- The local commands bind to `127.0.0.1` and check the `Host` header. Import and review are off unless [explicitly enabled](DEPLOYMENT.md#import-and-review).
