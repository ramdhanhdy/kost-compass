# Release A progress

Branch `build/release-a` · base `0c73e57` · last commit before this update `927e28c`.

| Milestone | State | Lanes |
|---|---|---|
| M0 Baseline | in progress | L01 running ; L02 done 24e896b |
| M1 Decisions | pending | L04 pending ; L09 pending  |
| M2 App | pending | L10 pending  |
| M3 Evidence | in progress | L03 done 7d89309; L05 pending ; L06 pending ; L07 pending  |
| M4 Synthetic pilot only | pending | L08 pending ; L14 pending  |
| M5 Synthetic analysis | pending | L11 pending  |
| M6 Local release | pending | L09 pending ; L12 pending ; L13 pending  |

## Evidence

- Baseline: 14 tests passed in 3.717 s (run folder `baseline/unittest.txt`); rank output saved.
- L02: 53 tests passed; 8 paths owned (gate.py tests and paths). Rank and rank help matched saved Windows output.
- L03: 83 tests passed; 13 paths owned (gate.py). The 30 parser tests use invented text only. Omitted findings remain unknown.

## Blockers

Real listing inputs and live connectors remain out of scope. Pilot access has not yet been tested.

## Deviations

Release B and real collection deferred under the run brief.
- Amendment 1 (26 Dec 2026): owner reports both credentials supplied. Only L14 may call ScaleDown and optionally Jev (TypeSafe), on the same invented pilot texts, with one combined USD 2.00 cap. Verify Jev endpoint ownership before use. No other lane may make outside calls. Credentials stay private.

## Next

Gate L01, freeze contracts, then launch L04, L11, L07, L05 and L06. Start L14 on the first available eligible seat after L07.
