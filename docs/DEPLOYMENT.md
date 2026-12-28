# Deployment and deletion

The package runs on one computer. A read-only copy with real listings is hosted at <https://kost-compass.vercel.app>.

## Run

Install from a checkout as in the [README](../README.md#quick-start). Keep the checkout: the demo reads `examples/demo` from it.

```
kost-compass demo --offline --port 8000
```

- The server listens on `127.0.0.1` only. Offline mode keeps offers in memory and makes no outbound request.
- Check it with `GET http://127.0.0.1:8000/health`.
- Stop with Ctrl+C. Restarting reloads the demo files; anything imported into memory is gone.
- To roll back, check out the previous commit and run the install command again.

## Real listings: the warehouse

Needs PostgreSQL 16 with PostGIS and the pipeline packages.

```
docker compose up -d
python -m pip install -e ".[web,pipeline]"
kost-compass warehouse bootstrap
kost-compass warehouse load-osm
kost-compass refresh --source rukita --source infokost --source pinhome --source cove --source sewakost
kost-compass app --port 8000
```

- `KOST_DATABASE_URL` names the database; every command also takes `--dsn`.
- `load-osm` downloads district borders, stops, places and the street names of Jakarta once into `var/lake/gis`. `--refresh` downloads again.
- `refresh` collects the named sources, stages them, reads new ad texts, then builds and checks the published tables. A failed check stops it with the reason. Without `--source` it only rebuilds.
- A site that refuses ends its own run; pages already fetched are kept. SewaKost waits 10 seconds between pages.
- `--max-pages` and `--max-listings` set how far a source is read. Pages fetched in the last 7 days are not asked for again, so a stopped run can simply be repeated.
- SewaKost lists its newest ads first and never removes old ones. The first 12 result pages for Jakarta Selatan reach back to about the start of 2025; most of what follows is older.
- Pinhome lists about 200 kosts in Jakarta Selatan on six result pages (`--max-pages 6 --max-listings 260`). Only the result pages say when an ad last changed. A room called free is believed for 90 days after that; an ad unchanged for two years is held back. Pinhome touched every ad on 11 June 2025, so that date is ignored.
- Mamikos answers plain requests with a browser check, so it is not collected. Load pages saved from a browser with `kost-compass warehouse load-saved FOLDER`, one subfolder per source.
- The app rereads published offers every five minutes. Travel time is estimated from distance unless `KOST_OSRM_BASE_URL` names a routing server.
- Daily run at 02.00 WIB: `dagster dev -m orchestration.definitions`.
- `kost-compass benchmark` prints how each page source and text reader performed.

To test the warehouse itself, set `KOST_TEST_DATABASE_URL` to a database the test may empty and run `python -m unittest discover -s tests/integration -t .`.

## The public app

```
kost-compass publish
cd app
pnpm install
pnpm build
pnpm preview
```

- `publish` writes `app/public/listings.json` and one file of details per kost in `app/public/kost/`. It refuses to replace them with nothing.
- Ads placed or last changed more than two years ago are held back as `outdated_ad`. SewaKost shows no date; its photo folders and ad numbers give the month. It lists new ads first, so its collection ends by itself after 30 outdated ads in a row. A result that says `limit of ... reached` was cut short: raise the limit.
- `kost-compass refresh --city jakarta-pusat` collects another city; repeat `--city` for several. A city is added in `registry.py`: its name on each site's results page. Its streets must lie inside the box in `warehouse/osm.py`, and its districts in `ingest/streets.py`.
- `kost-compass places` looks kosts up on Google Maps and stores rating, number of reviews and review text. Run it before `publish`; without it, Nilai kost is worked out from price and facilities.
  - It asks Parallel first (free without a key, but with a low limit that varies; it waits when refused. `PARALLEL_API_KEY` raises it to 600 a minute, billed after the free credit; every such search counts as USD 0.005 toward `--max-usd`, also while the credit lasts), then Exa (`EXA_API_KEY`, about USD 0.007 a search) for kosts still not found. `--max-usd` caps what a run may spend.
  - Whole answers stay in `raw.place_searches`. Parallel is asked again after 30 days, Exa after 180. `--reread` goes over the stored answers with a changed reader and pays nothing.
  - `TYPESAFE_API_KEY` lets Jev read each review once for twelve kinds of complaint.
  - A place is matched by rule only when name, number and position agree. Matches made by a person stay as they are.
- A kost found more than 500 m from its pin is not published, until the pin is corrected.
- `dist/` is a plain static site: any CDN can serve it. `pnpm preview` serves it compressed at http://127.0.0.1:4173.
- `pnpm single` writes one HTML file that works without a server, for trying it on a phone.
- After changing a site reader, run `kost-compass warehouse reread` to read the stored pages again without visiting the sites.

## Hosted copy (v0.1 snapshot vs. production spatial target)

> [!IMPORTANT]
> **Architectural Transition ([ADR 0002](decisions/0002-exact-coordinates-and-postgis-spatial-serving.md)):** The v0.1 live prototype described below strips map coordinates via `ingest.listings.shareable` and uses ten hardcoded landmarks. Under the production blueprint ([`design/00-platform-hld.md`](design/00-platform-hld.md) and [`design/03-enrichment-and-spatial-search-lld.md`](design/03-enrichment-and-spatial-search-lld.md)), the serving layer transitions to **PostgreSQL + PostGIS**, retaining validated exact building coordinates (`location_confidence`) for arbitrary user office pins and precomputed transit/amenity proximity while continuing to redact owner PII and keep raw HTML/full prose in private storage.

The current v0.1 live app is a Vercel Python function around `create_app(offline=False, token=None, hosts=None, listings=...)`. The folder it is deployed from is built by a script outside this repository.

- Rows pass through `ingest.listings.shareable`, which drops the ad text and map point and keeps the short phrases and rounded distances. The build stops if any room's costs change.
- With no token, import and review answer 403.
- Only a `public` folder is served as files. Without it, Vercel serves the code and the listing file as downloads.
- Pages ask search engines not to index them.

## Keys and private files

- The demo, `compare`, `evaluate` and the tests need no key.
- `.env.example` lists the variable names. Copy it to `.env` only for live provider calls. `.env`, `var/` and local databases are ignored by Git.
- The pilot's `run` command reads `SCALEDOWN_API_KEY` from `.env`, makes live calls that may be billed, and stops at a USD 2.00 cap counted in `var/private/pilot/`.
- Before committing or sharing anything, check it for keys, contact details and personal destinations.

## Import and review

Both are off by default. To enable them, set the environment variable `KOST_LOCAL_TOKEN` to a secret of your choice before starting on a loopback address, then send the same value in the `X-Kost-Token` header. The token stays in memory and is not printed. The app does not read it from `.env`.

| Endpoint | Body |
|---|---|
| `POST /api/import?format=jsonl` or `format=csv` | The file. This is a dry run that reports errors and duplicates |
| `POST /api/import?format=csv&commit=true` | The same file, stored |
| `POST /api/reviews` | JSON with `claim_id`, `claim_version`, `action`, `reason` |

`POST /api/reviews` records the decision, which `GET /api/offers/{offer_id}` then lists. It does not change the comparison or the `Detail iklan` screen: both keep the old value.

Blank templates: `examples/import-template.csv` and `examples/import-template.jsonl`. Files are limited to 2,000,000 bytes and 2,000 rows.

`kost-compass demo` keeps imports in memory and accepts only rows marked `synthetic` beside its demo offers. A persistent store at `var/private/kost.sqlite` is used only when the app is started from Python with `start('127.0.0.1', 8000, False)`; the command line does not offer this mode.

## Deleting data

Nothing is deleted automatically. Delete only what you mean to: there is no undo.

**One observation from the local store.** Find its ID in `GET /api/offers/{offer_id}` (an offer can have several), stop the app, then run from the folder that holds `var/`:

```python
from pathlib import Path
from kost_compass.store import open_store

with open_store(Path('var/private/kost.sqlite')) as store:
    print(store.purge_observation('obs-REPLACE-ME'))
```

It removes every stored offer bundle that carries the observation (whole, with anything else in that bundle), its claims and texts, related reviews, matching edges and cached provider results, and prints the counts.

It does **not** remove:

- files named by `private_artifact_ref` or `raw_artifact_ref`, such as raw provider replies;
- scenarios, saved overrides, run records, work items or source policies;
- the file you imported, `compare` outputs, `evaluate` output folders, downloaded exports or backups;
- anything a provider already received. ScaleDown's retention period is not documented.

Delete those separately.

**Everything local.** Stop the app and delete the `var/` folder, plus any output or downloaded file saved elsewhere. This includes `var/private/pilot/`: its raw replies cannot be recovered, and the record of spend against the pilot cap starts again from zero.
