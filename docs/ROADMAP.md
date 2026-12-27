# Roadmap

## Done: local release on invented data

- Offline comparison in the command line and an Indonesian app, with evidence, assumptions and export.
- Indonesian rules, provider adapters with cached replay, local import and store, rule-based match suggestions, offline evaluation replay.

## Done: live app on real ads

- 189 rooms from 198 ads on five sites, collected once on 26 December 2026.
- A [public read-only copy](https://kost-compass.vercel.app) without ad texts, contacts or map points.
- Travel made optional, with filters for resident, district and site.

## Done: warehouse in PostGIS

Pages, checked locations, cited terms and published offers now run through one refresh, and the app and `POST /api/search` read from it. What was built and what is left is listed in the [implementation plan](design/04-implementation-plan.md#build-status-27-december-2026).

## Pending

1. **Map screen** with pins, district warnings and filters for distance to rail, busway, gym, minimarket and mall. The search API already supports them.
2. **One set of reading rules.** `ingest.listings` builds offers and `evidence.rules` feeds the warehouse claims; both read deposit, electricity and minimum stay.
3. **Paid readers for gaps.** The router supports them; no key or spend is configured in `refresh`.
4. **Road travel times** from a routing server instead of distance estimates.
5. **Human labels** on real ads, to measure the readers.
6. **Hosted copy** on the warehouse. The public site still serves the old snapshot.
