# Kost Compass

Kost Compass compares Indonesian boarding-room (kost) offers by move-in cash, monthly cost and, if you travel somewhere regularly, travel time and fares. It shows which unanswered question could change the choice.

**[Open the live app](https://kost-compass.vercel.app)**: 189 real rooms in South Jakarta, from ads collected on 26 December 2026. [How it works](https://ramdhanhdy.vercel.app/work/kost-compass).

This repository holds the code and invented demo data. The real listings are not in it. Accuracy on real ads has not been measured.

![Comparison screen: room B costs Rp200.000 less per month than room A at 20 travel days; room C is held for review until its electricity cost is known](docs/screenshots/bandingkan-1440.png)

The picture shows the invented demo. More screens, with notes: [walkthrough](docs/WALKTHROUGH.md).

## Quick start

Python 3.11 or newer. Installing needs a package index; the demo then runs without keys, accounts or a network connection.

Windows (PowerShell):

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[web,dev]"
python -m unittest discover -s tests -v
kost-compass demo --offline
```

Linux or macOS:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[web,dev]"
python -m unittest discover -s tests -v
kost-compass demo --offline
```

Open <http://127.0.0.1:8000/> and stop the server with Ctrl+C. `--port N` changes the port. The app is in Bahasa Indonesia.

This release was built and tested on Windows with Python 3.12. CI runs the tests on Ubuntu with Python 3.11 and 3.12. macOS has not been tried. The browser tests use an installed Google Chrome and are skipped without it.

To use collected listings instead of the demo, put them in `var/private/listings.jsonl` (one JSON object per line; `src/kost_compass/ingest/listings.py` describes the fields) and run `kost-compass app`. That folder is ignored by Git, and no real listing is part of this repository.

The command line works without the web extra (`python -m pip install -e .`):

```bash
kost-compass compare --input examples/demo/offers.jsonl --scenario examples/demo/office20.json --output var/results.json
kost-compass compare --input examples/demo/offers.jsonl --scenario examples/demo/office04.json --output var/results04.json
kost-compass evaluate --manifest examples/demo/replay.json --offline
```

Add `--output-dir var/evaluation` to `evaluate` to write the report, tables and charts.

## Example decision reversal

Three offers, a six-month stay, a Rp2.700.000 monthly budget. Each travel day costs one round trip.

| Room | Rent per month | Round trip | Monthly cost, 20 travel days | Monthly cost, 4 travel days | Cash at move-in |
|---|---|---|---|---|---|
| A | Rp1.800.000 | 80 min | Rp2.700.000 | **Rp2.220.000** | Rp2.300.000 |
| B | Rp2.300.000 (first month Rp1.900.000) | 30 min | **Rp2.500.000** | Rp2.340.000 | Rp2.600.000 |
| C | Rp2.100.000 | 40 min | unknown, electricity not stated | unknown | Rp2.600.000 |

- At 20 travel days B is cheapest. At 4 days A is. Their monthly costs tie at 10 days.
- C stays visible for review. It fits the budget if electricity is at most Rp360.000 a month at 20 days (Rp552.000 at 4 days).
- Entering Rp150.000 for C's electricity makes C the cheapest at Rp2.490.000, as an assumption. The stored offer stays unknown.

A's Rp200.000 electricity is also a renter assumption, not a stated price.

## Measured results

The only published accuracy results are from a pilot on 49 short Indonesian texts, run on 26 December 2026. The expected values were written with the texts and are not human labels.

| | Rules | ScaleDown | Jev |
|---|---|---|---|
| Ordinary rent and period exact | 46/49 | 45/49 | not asked |
| Labels correct, five questions | 233/245 | 229/245 | not asked |
| Labels correct, three shared questions | 133/140 | 127/140 | 135/140 |
| Median time per successful call | under 1 ms | 21 to 25 s | 1.1 s |

30 of 188 ScaleDown attempts failed. The paired differences between rules and ScaleDown have 95% intervals that include zero, so this set does not separate them. Rules stay the default. Details, cost, failures and limits: [ScaleDown pilot report](docs/experiments/scaledown-pilot.md).

ScaleDown also read the 198 real ads. Its disagreements exposed errors in the rules and led to corrected facts in 33 rooms. That run has no human labels, so it gives no accuracy figure: [second reader on real ads](docs/experiments/scaledown-real-ads.md).

No accuracy result exists for real listings, renter preference or summary quality.

## Data

| Data | Content |
|---|---|
| `examples/demo/` | Three offers, scenarios, and a replay set (those three offers plus nine more) whose two "model" answer files were written by hand, not produced by any model |
| `examples/pilot/` | Pilot texts, expected values, rules output and answers recorded from real provider calls |
| Real listings | 189 rooms from Mamikos, Infokost, Pinhome, SewaKost and Rukita. Kept outside this repository; the live app shows a reduced copy |
| `research/sources/source-registry.json` | Status of the websites audited in the earlier experiment; no listing data |

See the [data card](docs/DATA-CARD.md).

## Architecture

```mermaid
flowchart LR
    ads["Collected ads<br/>kept outside Git"] --> listings["ingest.listings<br/>rules with cited text"]
    listings --> decision
    files["Offer files<br/>JSONL or CSV"] --> ingest["ingest<br/>policy, redaction"]
    ingest --> store[("store<br/>SQLite or memory")]
    store --> decision["decision<br/>ledger, gates, ranking"]
    scenario["Renter scenario"] --> decision
    decision --> cli["compare command"]
    decision --> web["web app<br/>local or hosted"]
```

Money and time are computed in Python from integer rupiah. No model takes part in a comparison. Evidence providers, entity matching and evaluation are separate packages; see [architecture](docs/ARCHITECTURE.md).

## Evaluation method

`evaluate` replays stored outputs against expected values, with grouped splits, seeded bootstrap intervals and an explicit "unavailable" for any metric without a measurement. The demo replay only shows that the method runs; it measures no model. See [methodology](docs/METHODOLOGY.md).

## Limitations

- Prices are a snapshot. Nothing here says a room is still available or good.
- The Indonesian rules cover only the phrasings they list.
- There is no routing. For collected ads, travel time and fares are estimated from straight-line distance.
- The hosted copy is read-only. Import and review work only on your own computer.

Full list: [limitations](docs/LIMITATIONS.md). Running, private data and deletion: [deployment](docs/DEPLOYMENT.md).

## Reproducibility

- The three `kost-compass` commands above run offline and need no key.
- `kost-compass evaluate --manifest examples/pilot/results/main.json --offline` recomputes the pilot scores from the stored answers (`overlap.json` for the three shared questions).
- Raw provider replies are not published, so the live calls themselves cannot be checked from this repository.
- The real listings and the scripts that collected them are not published, so the live app's numbers cannot be rebuilt from this repository.

## Roadmap

Next: human labels for real ads and a measured comparison on them, then a repeatable source with a documented basis for use. See the [roadmap](docs/ROADMAP.md).

## Earlier experiment

The project began as: "Kost discovery across multiple websites, with reproducible budget/distance calculations and **TypeSafe Jev** classifiers." Collection across websites was done once, for the live app, and is not part of this package.

That first version audited six more websites and ran a small live smoke test: 18 Jev answers on six records, five of them needing review. It measured no accuracy. See [source findings](docs/SOURCES.md) and [the experiment](docs/EXPERIMENT.md).

Its `rank` command still works and its output is unchanged:

```bash
kost-compass rank --input examples/schema-only.json --target-lat=-6.2374409 --target-lon=106.798634 --budget 2400000 --max-distance 3
```

`rank` orders a JSON array by monthly base-rent budget flag, then straight-line distance. It does not include bills, availability or travel routes, and unknown values stay visible. `examples/schema-only.json` shows the record shape with unknown values. Each record has:

- `name`, `source`, `source_url`: as observed.
- `price_idr`: integer or null; `price_period`: `month`, `first_month`, `year` or `unknown`.
- `latitude`, `longitude`: validated numbers or null; `coordinate_precision`: `property`, `address`, `area` or `unknown`.
- `room_text`: the text for the typed questions.

The Jev client, `kost_compass.jev.evaluate`, calls OpenCode Zen's typed endpoint `https://opencode.ai/zen/v1/systemone` with model `jev-1.13-free`, validates the response and has no paid fallback. Its confidence flags answers for review; it is not measured accuracy.

## License

MIT for the project code. Content from source websites remains subject to its own rights and terms.
