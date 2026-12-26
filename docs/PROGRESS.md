# Progress

## 26 December 2026: live app on real ads

- 198 ads collected from five sites, 189 rooms after joining duplicates. `kost-compass app` compares them.
- Travel is optional and off until a destination is chosen. Tabs renamed to `Perjalanan` and `Detail iklan`.
- Pushed to `main` and deployed at <https://kost-compass.vercel.app>. 388 tests pass on Windows; CI passes on Ubuntu.
- Open: human labels, accuracy on real ads, and scoring of the ScaleDown run on them.

The record below describes the release before this step and is kept as written.

# Release A — accepted locally

`build/release-a` · base `0c73e57` · last commit before this progress update `60e0711`. Demo and pilot inputs are invented. No push or deployment.

| Milestone | State | Completed lanes |
|---|---|---|
| M0 Baseline | Done | L01 contracts and golden fixtures, L02 legacy regression |
| M1 Decision | Done | L04 ledger, gates and sensitivity; L09 CLI |
| M2 App | Done | L10 five Indonesian screens, keyboard controls, export, 11 screenshots |
| M3 Evidence | Done | L03 rules, L05 SQLite, L06 local import, L07 evidence and replay |
| M4 Pilot | Authorized part done | L08 reversible matching, L14 live provider pilot |
| M5 Analysis | Fixture scope done | L11 grouped evaluation and offline tables |
| M6 Local release | Accepted | L09 packaging, L12 documentation, L13 review and recheck |

## Evidence

- Windows: baseline 14 tests. Final Python 3.11.6 and 3.12.6: 370 passed each. `gate.py accept` passed 12/12 checks, including 22 golden tests, unchanged rank output, offline replay, demo health and private-file rules. Run folder: `outputs/accept.json`, `outputs/unittest311.txt`.
- At 20 office days B costs Rp2,500,000/month; at four days A wins at Rp2,220,000. C's electricity limits are Rp360,000 and Rp552,000. Unknown stays null.
- [Pilot](experiments/scaledown-pilot.md): ordinary rent and period correct on 46/49 for rules and 45/49 for ScaleDown. Paired interval includes zero. 30/188 ScaleDown attempts failed. Trial and reserves included: USD 0.1653 counted against USD 2, not an invoice. Keep rules as default.
- Chrome: 360 and 1440 px, both themes, keyboard, override and reset. Five design findings repaired. Release recheck: 10 resolved, none open. See [walkthrough](WALKTHROUGH.md).

## Deviations and decisions

- Contract 1.0: review commitments beyond the stay without a limit; keep missing objectives unranked. Normalize file line endings for portable hashes. Split fixture round trips evenly; A's electricity is an assumption. Setup fees count once; shared estimates respect evidence and cannot invent promotions. An over-limit leg proves failure.
- Policy data ships separately from the historical registry. No automatic merges. Import rejects inconsistent rent evidence; direct comparison trusts normalized charges. Reviews record decisions without changing offers.
- Amendment 1 restricted live requests to L14. The free Jev endpoint used no credential. Replay preserves historical cost fields. Only new calls use corrected billing handling.
- Amendments 2–3: one header label, local fonts and two themes. Light accent text is darker for contrast. Slider changes replace browser history; use the undo link. URL assumptions reset without mutating evidence. Missing coordinates use a table. Import and review are opt-in loopback APIs.
- Evaluation counts all claimed fits, treats failed outputs as wrong, and withholds regret without verification. Early ablations show known sums and gaps. Sensitivity uses endpoints, not invented probabilities. Packaging drops unused Beautiful Soup and uses setuptools 77+ for SPDX.

## Blockers and next step

No Release A blocker. Real data, site permissions, live connectors, human labels, real routes and Release B remain pending. No real-world accuracy claim. See [limitations](LIMITATIONS.md). Next: independently annotate the 12 stored summary packets for unsupported amounts and missing conflicts, without new calls. Reproduce locally with `kost-compass demo --offline` after the [editable install](../README.md).
