# Limitations

## Data

- The live app holds 189 rooms from 198 ads on five sites, collected once on 26 December 2026. It is not a complete or random sample of South Jakarta, so do not use it to estimate price levels.
- Prices do not update, and nobody checked whether a room is still free.
- The rules found no electricity amount in any of the 189 ads, and for 99 they found no statement about who pays it. 85 of those ads never mention electricity. Most monthly totals therefore rest on one shared estimate that has no source.
- No connector exists in this package. No site gave permission for collection, and the terms of some restrict copying; see [sources](SOURCES.md).
- "Advertised available" repeats what a text says. It is not a vacancy check.

## Comparison

- Results are only as good as the offers and the scenario. A wrong input gives a confident, wrong total.
- There is no routing or geocoding. In the demo, times and fares are input values. For collected ads they are estimated from straight-line distance, and for 89 rooms only the district is known.
- Costs outside the recorded categories, such as meals, are not compared.
- The demo offers have no coordinates, so the app shows the location table and no schematic.

## Indonesian text

- Accuracy on real ads has not been measured. That needs answers checked by a person.
- The rules read only the phrasings they list. In the pilot they missed "minimal sewa N bulan", "pakai token masing-masing", "Listrik: token, bayar sendiri" and "1jt250rb". Treat a missing finding as unknown.
- A minimum stay quoted only as its length, such as "3 bulan", loses its value.
- A text containing instructions is flagged for review, but planted values in it are still returned as claims. Check flagged texts by hand.
- One model answer with a rewritten amount causes the whole extraction to be refused, including its valid spans.

## Models

- Published pilot results come from short invented texts, one run, one machine. Intervals for rules against ScaleDown include zero.
- ScaleDown calls took over 20 seconds at the median and failed often; its input limits, quotas and retention are undocumented. No invoice was checked.
- Jev was run through OpenCode's free endpoint. Free access and its authentication rules can change. Its cost shows as unavailable in the evaluation tables.
- Model confidence is not calibrated accuracy.

## Matching

- The `resolution` package only suggests; a reviewer decides. Its thresholds are chosen, not calibrated, and no screen or command uses it.
- The live app's nine joined ads used a simpler name and distance rule. Missed or wrong joins were not counted.

## Application

- There are no accounts. The hosted copy is read-only; import and review need a token and a loopback address.
- Import and review are API endpoints without screens. The app records no runs, so `/api/runs/{id}` answers 404.
- A review decision is only recorded. The comparison and the `Detail iklan` screen keep the old value, even after a correction.
- The demo reads `examples/demo` from a checkout. A built wheel does not carry those files.
- Checked in Chrome only; the styles need a browser from 2024 or later.

## Verification

- Tested on Windows, and by CI on Ubuntu. macOS is untested.
- [Deletion](DEPLOYMENT.md#deleting-data) covers the database, not files it merely points to, exports or a provider's copies.
