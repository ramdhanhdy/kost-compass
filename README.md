# Kost Compass

Kost Compass compares Indonesian boarding-room (*kost*) offers by move-in cash, true stay-horizon monthly cost, commute time/fares to your office or project site, and walking proximity to transit and daily amenities—surfacing the exact unanswered questions (such as unknown electricity) that could flip the best choice.

![Comparison screen: room B costs Rp200.000 less per month than room A at 20 travel days; room C is held for review until its electricity cost is known](docs/screenshots/bandingkan-1440.png)

More screens: [UI walkthrough](docs/WALKTHROUGH.md).

## Quick start (offline local demo)

Requires Python 3.11+. The offline demo runs with zero API keys, database servers, or network calls.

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

Open <http://127.0.0.1:8000/> and stop the server with Ctrl+C (`--port N` changes the port).

Command-line comparison works without the `web` extra (`python -m pip install -e .`):

```bash
kost-compass compare --input examples/demo/offers.jsonl --scenario examples/demo/office20.json --output var/results20.json
kost-compass compare --input examples/demo/offers.jsonl --scenario examples/demo/office04.json --output var/results04.json
```

## Example decision reversal

Three offers, a six-month stay, a Rp2.700.000 monthly budget. Each office day costs one round trip:

| Room | Rent per month | Round trip | Monthly cost (20 travel days) | Monthly cost (4 travel days) | Cash at move-in |
|---|---|---|---|---|---|
| A | Rp1.800.000 | 80 min | Rp2.700.000 | **Rp2.220.000** | Rp2.300.000 |
| B | Rp2.300.000 (first month Rp1.900.000) | 30 min | **Rp2.500.000** | Rp2.340.000 | Rp2.600.000 |
| C | Rp2.100.000 | 40 min | unknown (electricity unstated) | unknown | Rp2.600.000 |

- At 20 travel days **B** is cheapest; at 4 days **A** is. Their monthly costs tie at 10 days.
- **C** stays visible in `review`: it fits the budget if electricity is at most Rp360.000/month at 20 days. Entering Rp150.000 as a renter assumption makes C the cheapest at Rp2.490.000 without mutating the stored observation.

## Architecture & Documentation

Money, lease commitments (`beyond_stay_idr`), gates, thresholds, and Pareto dominance are computed deterministically in Python (`kost_compass.decision`) from integer rupiah—no LLM ever takes part in financial comparison.

- [**Documentation Map**](docs/README.md)
- [**Production Platform HLD (`docs/design/00-platform-hld.md`)**](docs/design/00-platform-hld.md) — PostGIS + Object Lake + `dbt` Medallion ("dbt Sandwich") + Dagster + Pluggable Multi-Provider Router & Live Spatial Search
- [**LLD 01 — Ingestion & Source Unpackers**](docs/design/01-ingestion-and-adapters-lld.md)
- [**LLD 02 — PostGIS Warehouse & dbt**](docs/design/02-warehouse-and-dbt-lld.md)
- [**LLD 03 — Pluggable Evidence, Benchmarking & Spatial Search**](docs/design/03-enrichment-and-spatial-search-lld.md)
- [**Domain Contracts**](docs/CONTRACTS.md) · [**Source Reconnaissance**](docs/SOURCES.md) · [**Deployment**](docs/DEPLOYMENT.md) · [**Roadmap**](docs/ROADMAP.md)

## License

MIT.
