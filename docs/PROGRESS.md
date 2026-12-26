# Release A progress

Branch `build/release-a` · base `0c73e57` · last commit before this update `a238d79`.

| Milestone | State | Lanes |
|---|---|---|
| M0 Baseline | done | L01 done 5023a3d; L02 done 24e896b |
| M1 Decisions | in progress | L04 running ; L09 pending  |
| M2 App | pending | L10 pending  |
| M3 Evidence | done | L03 done 7d89309; L05 done bc55864; L06 done 4cf498b; L07 done 030bce3 |
| M4 Synthetic pilot only | in progress | L08 done a238d79; L14 queued  |
| M5 Synthetic analysis | in progress | L11 running  |
| M6 Local release | pending | L09 pending ; L12 pending ; L13 pending  |

## Evidence

- Baseline: 14 tests passed in 3.717 s (run folder `baseline/unittest.txt`); rank output saved.
- L02: 53 tests passed; 8 paths owned (gate.py tests and paths). Rank and rank help matched saved Windows output.
- L03: 83 tests passed; 13 paths owned (gate.py). The 30 parser tests use invented text only. Omitted findings remain unknown.
- L01: gate.py paths passed (25 paths). 123/141 tests passed; all 18 errors were golden comparisons awaiting L04. Golden file matched byte for byte.
- L05: 12 storage tests passed; 153 total, only 18 expected golden errors (gate.py and discovery). Purging database rows does not erase private files.
- L06: 21 ingest tests passed; 174 total, only 18 golden errors. All 7 site policies await review; no network transport. Redaction is pattern-based, not a privacy guarantee.
- L07: 22 new evidence/provider tests passed with local fakes. Gate: 212 tests, only 18 expected golden errors.
- L08: 16 matching tests passed; gate still showed only 18 expected golden errors. No labeled pairs for precision or recall.

## Blockers

Real listing inputs and live connectors remain out of scope. Pilot access has not yet been tested.

## Deviations

Release B and real collection deferred under the run brief.
- Amendment 1 (26 Dec 2026): owner reports both credentials supplied. Only L14 may call ScaleDown and optionally Jev (TypeSafe), on the same invented pilot texts, with one combined USD 2.00 cap. Verify Jev endpoint ownership before use. No other lane may make outside calls. Credentials stay private.
- Commitments beyond the stay require review without a commitment limit. Unranked keeps eligible rows with no objective value visible. File digests normalize CRLF for portability. A’s electricity is a scenario assumption, not observed. Invented round trips split evenly because leg data is absent.
- Source triage lives in ingest/policy.py to avoid package data and preserve the historical registry. Import helpers remain outside frozen v1.0.
- L07 accepts a caller-supplied ScaleDown transport because only L14 may verify provider documentation online.
- Matching never merges automatically: uncalibrated thresholds and contradictory links require a reviewer.

## Next

Launch L14 when L04 or L11 frees a seat. Start L10 after L04 and L09 once both are committed.
