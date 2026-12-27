# Source reconnaissance

Three independent scouts checked six additional websites on **30 September 2026**. They checked actual listing pages, pagination or scrolling, structured data and crawl directives, not just homepages or search-engine snippets.

**Update, 26 December 2026.** For the live app, 198 South Jakarta ads were collected from Mamikos, Infokost, Pinhome, SewaKost and Rukita. Papikost and Cove were not part of that batch. The live copy holds name, district, price, link, rounded distances and short phrases. The findings below are from September.

## Mamikos
- [Verified Kebayoran Baru results](https://mamikos.com/kost/kost-kebayoran-baru-jakarta-murah)
- Actual room records were present in public Vue state and card attributes. In the tested browser, results remained visually skeletal, so this is **data hydration verified**, not a claim that every result card rendered correctly.
- Scrolling and a page 1 → page 2 transition were verified; record titles and displayed result range changed.
- Public room details provided prices, availability labels and property map points.
- Separate first-month promotions from recurring rent; separate room types from buildings.

## Pinhome
- [Verified Kebayoran Baru kost catalogue](https://www.pinhome.id/kost/kec-kebayoran-baru-1274)
- Visible rental cards, public detail links, pagination and scrolling were verified. Keep kost-rental routes separate from kost-building sales routes.
- Monthly and annual offerings coexist; minimum commitments and advertised availability require separate fields.
- The three sampled room pages had malformed JSON-LD coordinate tokens. Original tokens were preserved; no silently repaired points or advertisement-based distance guesses enter the ranking.

## Infokost
- [Verified South Jakarta results](https://infokost.id/kost/jakarta-selatan)
- Public server-rendered lists and room details were extractable. Parent verification re-fetched the list and one sample detail with successful HTTP responses.
- Observed anchors include related/recommended rooms; link counts are not primary-result counts or a verified full inventory total.
- Sampled properties overlap the existing Rukita inventory. Cross-domain deduplication keeps room counts accurate.

## SewaKost
- [Verified South Jakarta results](https://www.sewakost.com/kost/jakarta/jakarta-selatan/)
- Independent-owner listings, direct public details and server-rendered pagination were verified. Parent verification re-fetched the list and one sample detail.
- The published 10-second crawl delay was used during parent verification.
- Some price fields omit the billing period and a sample map point was outside the advertised Jakarta area. These are review cases for the clean stage.

## Papikost
- [Public website](https://papikost.com/)
- Actual priced rental cards were observed, but the tested Jakarta search route had zero results. A working Jakarta adapter needs a route or query that returns listings.

## Cove
- [Public website](https://cove.id/)
- A public directory contained real room-detail links; sampled public detail payloads included monthly-price rows, coordinates and availability.
- A browser scroll attempt did not change position; scrolling and infinite loading remain unverified. The directory/details are the data evidence.

## Adapter checklist

1. Configure collection bounds, delays and a source policy for each enabled adapter.
2. Collect bounded batches with exact source URLs, timestamps and billing-period evidence.
3. Deduplicate buildings **and** room types; keep source links.
4. Calculate straight-line distance only from valid property/address points; keep area proxies and malformed coordinates out of hard proximity decisions.
5. Apply Jev to narrow semantic questions after numeric checks, with review on missing/conflicting evidence.

Machine-readable source registry: [`src/kost_compass/ingest/connectors/registry.py`](../src/kost_compass/ingest/connectors/registry.py).
