# Limitations

## Data

- There is no real corpus. Coverage, freshness, availability and real price levels are unknown.
- No live connector exists. No source currently grants automated collection.
- "Advertised available" repeats what a text says. It is not a vacancy check.

## Comparison

- Results are only as good as the offers and the scenario. A wrong input gives a confident, wrong total.
- There is no routing or geocoding. Times and fares are input values; straight-line distance is context only.
- Costs outside the recorded categories, such as meals, are not compared.
- The demo offers have no coordinates, so the app shows the location table and no schematic.

## Indonesian text

- The rules read only the phrasings they list. In the pilot they missed "minimal sewa N bulan", "pakai token masing-masing", "Listrik: token, bayar sendiri" and "1jt250rb". Treat a missing finding as unknown.
- A minimum stay quoted only as its length, such as "3 bulan", loses its value.
- A text containing instructions is flagged for review, but planted values in it are still returned as claims. Check flagged texts by hand.
- One model answer with a rewritten amount causes the whole extraction to be refused, including its valid spans.

## Models

- Pilot results come from short invented texts, one run, one machine. Intervals for rules against ScaleDown include zero.
- ScaleDown calls took over 20 seconds at the median and failed often; its input limits, quotas and retention are undocumented. No invoice was checked.
- Jev was run through OpenCode's free endpoint. Free access and its authentication rules can change. Its cost shows as unavailable in the evaluation tables.
- Model confidence is not calibrated accuracy.

## Matching

- Matching only suggests; a reviewer decides. Its thresholds are chosen, not calibrated, and no screen or command uses it.

## Application

- Single user, local only. There is no account system, and it is not built to be exposed to the internet.
- Import and review are API endpoints without screens. The demo records no runs, so `/api/runs/{id}` answers 404.
- A review decision is only recorded. The comparison and the Bukti screen keep the old value, even after a correction.
- The demo reads `examples/demo` from a checkout. A built wheel does not carry those files.
- Checked in Chrome only; the styles need a browser from 2024 or later.

## Verification

- Tested on Windows. Linux and macOS are untested; the CI workflow has not run for this release.
- [Deletion](DEPLOYMENT.md#deleting-data) covers the database, not files it merely points to, exports or a provider's copies.
