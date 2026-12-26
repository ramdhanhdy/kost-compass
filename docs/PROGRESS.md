# Release A progress

Branch `build/release-a` · starting and last product commit `0c73e57`.

| Milestone | State | Lanes |
|---|---|---|
| M0 Baseline | Starting | L01 contracts, L02 regression tests: running |
| M1 Decisions | Pending | L04 ledger, L09 CLI |
| M2 App | Pending | L10 |
| M3 Evidence | Starting | L03 rules running; L05 store, L06 import, L07 providers pending |
| M4 Pilot only | Pending | L08 matching, L14 ScaleDown |
| M5 Synthetic analysis | Pending | L11 |
| M6 Local release | Pending | L09, L12 docs, L13 review |

Baseline: 14 tests passed in 3.717 s (`baseline/unittest.txt` in the run folder). Legacy rank output saved. No pilot measurements.

## Blockers
No real data or live connector authorization. ScaleDown key absent at packaging; L14 must check before any pilot call.

## Deviations
Release B, real benchmarks and collection deferred under the run brief.

## Next
Inspect receipts and files, then run `gate.py paths` and `gate.py tests` for each. Freeze L01 before dependent work. Prioritize L07 then L14.
