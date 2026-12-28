# Kost Compass

Kost Compass helps people find a boarding room (*kost*) in Jakarta. Say where you go every day, what you can pay and who the room is for; the map then shows the kosts that fit, how far each one is, and whether it is worth its price.

**Live:** <https://kost-compass.vercel.app> (in Indonesian)

- **Search** by campus, office area, station or district, across all five cities of Jakarta.
- **Kost value**, 0 to 100, from the rent against similar kosts nearby, the facilities and the Google rating. When an ad says too little, the page says so and gives no number.
- **What to check on a visit**, taken from recent reviews, and a ready message with the questions the ad leaves open.
- **Shortlist** that compares saved kosts side by side and can be shared as a link.

Every kost links to its original ad. The site holds a dated copy: ask the owner whether a room is still free.

## How it works

1. **Collect.** Public ads from Rukita, Cove, Pinhome, Infokost, SewaKost and Mamikos, one page at a time with each site's delay. Every page is kept, so a changed reader needs no second visit.
2. **Clean and check.** dbt models in PostgreSQL + PostGIS hold back outdated ads, impossible prices and pins that contradict the written address, and join ads for one house across sites.
3. **Add context.** Distance to stations, shops and clinics from OpenStreetMap; ratings and reviews from Google Maps.
4. **Publish.** Checked offers become static files for a small Svelte app. The site needs no database or server.

The public app is in [`app/`](app), the pipeline in [`src/kost_compass`](src/kost_compass) and [`transform/`](transform). [Deployment](docs/DEPLOYMENT.md) has the commands. Collected ads are not in this repository.

## Cost comparison on invented data

An earlier part of the project compares offers by monthly cost, move-in cash and travel over a whole stay. It runs offline on three invented offers.

![Comparison screen: room B costs Rp200.000 less per month than room A at 20 travel days; room C is held for review until its electricity cost is known](docs/screenshots/bandingkan-1440.png)

More screens: [UI walkthrough](docs/WALKTHROUGH.md).

### Run it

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

### Example: travel days change the answer

Three offers, a six-month stay, a Rp2.700.000 monthly budget. Each office day costs one round trip:

| Room | Rent per month | Round trip | Monthly cost (20 travel days) | Monthly cost (4 travel days) | Cash at move-in |
|---|---|---|---|---|---|
| A | Rp1.800.000 | 80 min | Rp2.700.000 | **Rp2.220.000** | Rp2.300.000 |
| B | Rp2.300.000 (first month Rp1.900.000) | 30 min | **Rp2.500.000** | Rp2.340.000 | Rp2.600.000 |
| C | Rp2.100.000 | 40 min | unknown (electricity unstated) | unknown | Rp2.600.000 |

- At 20 travel days **B** is cheapest; at 4 days **A** is. Their monthly costs tie at 10 days.
- **C** stays visible in `review`: it fits the budget if electricity is at most Rp360.000/month at 20 days. Entering Rp150.000 as a renter assumption makes C the cheapest at Rp2.490.000 without mutating the stored observation.

## Documentation

Money, lease commitments (`beyond_stay_idr`), gates, thresholds, and Pareto dominance are computed deterministically in Python (`kost_compass.decision`) from integer rupiah—no LLM ever takes part in financial comparison.

- [**Documentation Map**](docs/README.md)
- [**Production Platform HLD (`docs/design/00-platform-hld.md`)**](docs/design/00-platform-hld.md) — PostGIS + Object Lake + `dbt` Medallion ("dbt Sandwich") + Dagster + Pluggable Multi-Provider Router & Live Spatial Search
- [**LLD 01 — Ingestion & Source Unpackers**](docs/design/01-ingestion-and-adapters-lld.md)
- [**LLD 02 — PostGIS Warehouse & dbt**](docs/design/02-warehouse-and-dbt-lld.md)
- [**LLD 03 — Pluggable Evidence, Benchmarking & Spatial Search**](docs/design/03-enrichment-and-spatial-search-lld.md)
- [**Domain Contracts**](docs/CONTRACTS.md) · [**Source Reconnaissance**](docs/SOURCES.md) · [**Deployment**](docs/DEPLOYMENT.md) · [**Roadmap**](docs/ROADMAP.md)

## License

MIT.
