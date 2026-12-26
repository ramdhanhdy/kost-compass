# Roadmap

## Done: local release on invented data

- Offline comparison in the command line and an Indonesian app, with evidence, assumptions and export.
- Indonesian rules, provider adapters with cached replay, local import and store, rule-based match suggestions, offline evaluation replay.
- A bounded [ScaleDown and Jev pilot](experiments/scaledown-pilot.md).

## Done: live app on real ads

- 189 rooms from 198 ads on five sites, collected once on 26 December 2026.
- A [public read-only copy](https://kost-compass.vercel.app) without ad texts, contacts or map points.
- Travel made optional, with filters for resident, district and site.

## Pending

1. **A repeatable source.** Renter-supplied, licensed or otherwise cleared records, so prices can be refreshed.
2. **Human labels.** A separate development pool and a frozen held-out set.
3. **Measured comparison** on real text: rules, ScaleDown, Jev and a general model; blinded summary checks. ScaleDown has read the collected ads and its answers were used to [correct the rules](experiments/scaledown-real-ads.md); scoring needs the labels in item 2, on ads the rules were not corrected on.
4. **Connector** for one source with a documented basis. None exists today.
5. **Routes and matching.** Verified travel times, and matching measured on labeled pairs.
6. **Case study** with real denominators, uncertainty and failures.

Smaller fixes found by the pilot: the missed phrasings in the rules, minimum stay quoted as a length, refusing only the non-literal span of a model answer, and holding back claims from texts with instructions.

## Earlier plan

The first version of this roadmap covered:

1. A public repository with a reproducible command line, tests, budget arithmetic and labeled straight-line distance.
2. Source discovery by three independent scouts across six websites beyond Rukita, counting a source only when real listing data was observed. Technical access is not permission to collect.
3. Connectors after policy checks, with source links, observation times, price periods and extraction evidence; no invented prices or coordinates.
4. Narrow typed Jev questions (availability, electricity, bathroom, inconsistencies), with amounts computed in code and a free model without paid fallback.
5. A real-data example with stated coverage and freshness.

Items 1 and 2 were completed; see [source findings](SOURCES.md) and [the experiment](EXPERIMENT.md). A real-data example (item 5) is now live; items 3 and 4 continue in the pending list above.
