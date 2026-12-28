# Roadmap

## Done: local release on invented data

- Offline comparison in the command line and an Indonesian app, with evidence, assumptions and export.
- Indonesian rules, provider adapters with cached replay, local import and store, rule-based match suggestions, offline evaluation replay.

## Done: live app on real ads

- 189 rooms from 198 ads on five sites, collected once on 26 December 2026.
- A public read-only copy, since replaced, without ad texts, contacts or map points.
- Travel made optional, with filters for resident, district and site.

## Done: warehouse in PostGIS

Pages, checked locations, cited terms and published offers now run through one refresh, and the app and `POST /api/search` read from it. What was built and what is left is listed in the [implementation plan](design/04-implementation-plan.md#build-status-27-december-2026).

## Done: public app on the warehouse

- Mulai, Cari, Detail kost and Simpanan of the [new design](design/05-user-stories.md), on ads from all five cities of Jakarta.
- Google ratings, points to check on a visit, and one kost for the ads of one house.

## Pending

1. **Scheduled refresh** away from the laptop, with a deploy only after the data checks pass.
2. **Remove the first interface** in `src/kost_compass/web`.
3. **One set of reading rules.** `ingest.listings` builds offers and `evidence.rules` feeds the warehouse claims; both read deposit, electricity and minimum stay.
4. **Paid readers for gaps.** The router supports them; no key or spend is configured in `refresh`.
5. **Road travel times** from a routing server instead of distance estimates.
6. **Human labels** on real ads, to measure the readers.
