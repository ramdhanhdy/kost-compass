# Release A progress

Branch `build/release-a` · base `0c73e57` · last commit before this update `9bedd0d`.

| Milestone | State | Lanes |
|---|---|---|
| M0 Baseline | done | L01 done 5023a3d, 0d5b027; L02 done 24e896b |
| M1 Decisions | done | L04 done 70b5c9e; L09 done 77fa630 |
| M2 App | done | L10 done 4c49f2f, bce53eb, dee260b, 22a28b5, ea15b62 |
| M3 Evidence | done | L03 done 7d89309; L05 done bc55864, 7c5be9a; L06 done 4cf498b, f472ebc; L07 done 030bce3, d52545b |
| M4 Synthetic pilot only | done | L08 done a238d79; L14 done a191ed7, 9bedd0d |
| M5 Synthetic analysis | done | L11 done ad3bfd2, 5718e22 |
| M6 Local release | recheck pending | L09 done 77fa630; L12 done fde1581, 377b6dc; L13 done 83b37ae |

## Evidence

- Baseline: 14 tests passed in 3.717 s (run folder `baseline/unittest.txt`); rank output saved.
- L02: 53 tests passed; 8 paths owned (gate.py tests and paths). Rank and rank help matched saved Windows output.
- L03: 83 tests passed; 13 paths owned (gate.py). The 30 parser tests use invented text only. Omitted findings remain unknown.
- L01: gate.py paths passed (25 paths). 123/141 tests passed; all 18 errors were golden comparisons awaiting L04. Golden file matched byte for byte.
- L05: 12 storage tests passed; 153 total, only 18 expected golden errors (gate.py and discovery). Purging database rows does not erase private files.
- L06: 21 ingest tests passed; 174 total, only 18 golden errors. All 7 site policies await review; no network transport. Redaction is pattern-based, not a privacy guarantee.
- L07: 22 new evidence/provider tests passed with local fakes. Gate: 212 tests, only 18 expected golden errors.
- L08: 16 matching tests passed; gate still showed only 18 expected golden errors. No labeled pairs for precision or recall.
- L04: all 309 tests passed including 22 golden cases (gate.py). No golden errors remain.
- L11: 309 tests passed, including 37 evaluation cases. Replay uses 12 invented offers, not measured model performance.
- L09: all 314 tests passed after fixing a four-day assertion that used the twenty-day threshold. Live loopback startup awaits acceptance.
- L10 first pass: 339 tests passed. Desktop and mobile screenshots inspected; commit held for startup credential handling.
- L10 repair: 356 tests ran, 1 skipped, no failures. Chrome exercised 360 and 1440 px, override/reset and unknown evidence. Import and review default off; no token printed.
- Amendment 2: 357 tests, one unpublished-pilot skip. Browser checks and ten refreshed screenshots cover one header label.
- Design: 359 tests, one pilot skip. L10 Chrome audit covered 29 states at four widths in both themes; three exports were byte-identical. Eleven screenshots inspected.
- Independent design review: 31 browser/web tests passed. One ambiguous chart and four smaller presentation or touch-target issues sent for repair.
- Design repair: 361 tests, one pilot skip. Both chart ends labeled, 44 px citation targets tested, electricity grouping, mobile dates and facility labels corrected.
- L14: 361 tests passed, no skips. docs/experiments/scaledown-pilot.md: rent + period rules 46/49 vs ScaleDown 45/49; 30/188 ScaleDown attempts failed. USD 0.16527530 counted incl. reserves and trial; invoice unknown. Free Jev used no key.
- L12: 185 paths owned, 361 tests passed. Tracked var/ exclusion works without a clone-local rule. Replay manifest loads 3 + 9 offers.
- L13: 361 tests passed on 3.12, but 3.11 failed on Fraction formatting. Review found 2 major and 8 minor issues. Independent ledger check: 0 mismatches in 6,000 offers.
- Review repairs: gate passed all 370 tests after provider, purge and report fixes. Historical replies remain frozen.

## Blockers

No real corpus, live connectors or human evaluation. Pilot intervals include zero; no evidence to replace rules.

## Deviations

Release B and real collection deferred under the run brief.
- Amendment 1 (26 Dec 2026): owner reports both credentials supplied. Only L14 may call ScaleDown and optionally Jev (TypeSafe), on the same invented pilot texts, with one combined USD 2.00 cap. Verify Jev endpoint ownership before use. No other lane may make outside calls. Credentials stay private.
- Commitments beyond the stay require review without a commitment limit. Unranked keeps eligible rows with no objective value visible. File digests normalize CRLF for portability. A’s electricity is a scenario assumption, not observed. Invented round trips split evenly because leg data is absent.
- Source triage lives in ingest/policy.py to avoid package data and preserve the historical registry. Import helpers remain outside frozen v1.0.
- L07 accepts a caller-supplied ScaleDown transport because only L14 may verify provider documentation online.
- Matching never merges automatically: uncalibrated thresholds and contradictory links require a reviewer.
- Authorized L01 clarification in docs/CONTRACTS.md: setup fees apply once at signing, not monthly. Shared assumptions respect observed bounds, cannot invent promotions and flag ambiguity only for unresolved matches. One over-limit leg proves failure; otherwise a missing leg remains unknown.
- Count false affordability across every claimed fit. Regret needs complete verification and a single choice. Failed outputs count as wrong. Early ablations expose unknowns alongside known sums. Sensitivity uses endpoints rather than invented distributions.
- Removed unused Beautiful Soup and require setuptools 77 for SPDX licensing. Rank stdout and help stay fixed; top-level usage now lists all commands.
- Page URLs carry assumptions for reproducible reset. Import and review are loopback opt-in APIs, not screens. Missing coordinates use a table; no external map.
- Amendment 2: one Data simulasi label in each screen header, no repeated notices. Evaluasi keeps one pending message. Machine markers stay. Explain invented demo data once near the top of each document.
- Amendment 3: match the portfolio with local licensed fonts, dark and light themes and a new decision-first layout. Keep endpoints and calculations unchanged.
- Slider updates replace browser history; use the change-page undo link. Limits collapse beside the answer. Chart retains crossings and dashed known minima. Light accent text is darker for contrast.

## Next

Recheck the ten review findings only and run Python 3.11 verification, then clean acceptance.
