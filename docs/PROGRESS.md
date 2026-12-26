# Release A progress

Branch `build/release-a` · base `0c73e57` · last commit before this update `24e896b`.

| Milestone | State | Lanes |
|---|---|---|
| M0 Baseline | in progress | L01 running ; L02 done 24e896b |
| M1 Decisions | pending | L04 pending ; L09 pending  |
| M2 App | pending | L10 pending  |
| M3 Evidence | in progress | L03 running ; L05 pending ; L06 pending ; L07 pending  |
| M4 Synthetic pilot only | pending | L08 pending ; L14 pending  |
| M5 Synthetic analysis | pending | L11 pending  |
| M6 Local release | pending | L09 pending ; L12 pending ; L13 pending  |

## Evidence

- Baseline: 14 tests passed in 3.717 s (run folder `baseline/unittest.txt`); rank output saved.
- L02: 53 tests passed; 8 paths owned (gate.py tests and paths). Rank and rank help matched saved Windows output.

## Blockers

No real inputs or live connector authorization. ScaleDown key absent at packaging; pilot access unverified.

## Deviations

Release B and real collection deferred under the run brief.

## Next

Inspect L01 and L03 on return. Once contracts pass, freeze them and start L04 and L11; prioritize L07 when both prerequisites pass.
