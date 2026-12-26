# Data card

Every dataset shipped with this release is invented (`data_kind: synthetic`). None is a sample of the Jakarta kost market, and none may be used to estimate prices, supply or model accuracy on real listings.

## Demo: `examples/demo/`

| Item | Content |
|---|---|
| Offers | Three rooms, A, B and C, with short Indonesian snippets and separate facts the snippets leave out |
| Scenarios | The same renter with 20 and 4 office days |
| Source | The acceptance fixture of the build handoff (`golden-scenario.json`), including travel times and fares |
| Purpose | Show the ledger, the gates, the unknown-cost threshold and the change of order |

The fixture gives round trips, which are split evenly into two legs. A's Rp200.000 electricity is a renter assumption.

## Replay: `examples/demo/replay/`

| Item | Count |
|---|---|
| Offers | 12 from two inputs: the 3 demo rows in `examples/demo/offers.jsonl` and 9 more in `examples/demo/replay/offers.jsonl` |
| Evaluation cases | 50 |
| Candidate pairs for matching | 10 |
| Scenarios | 3 (4, 12 and 20 office days) |
| Answer files | 2, from systems called `simulated-a` and `simulated-b` that do not exist |

The answers, confidences and failures in the answer files were written by hand for the fixture; no model was called. Metrics computed from them test the evaluation code and nothing else.

## Pilot: `examples/pilot/`

| Item | Content |
|---|---|
| Texts | 49 short listing texts from 46 kosts, plus 12 claim packets for summaries |
| Expected values | Written with the texts by the coding agent and frozen before the first model call. Not human labels |
| Answers | Stored rules output, and ScaleDown and Jev answers recorded from real calls |
| Known bias | The author had seen the rules and the list of hard cases; hard cases are overrepresented |

Only these texts were sent to outside providers.

## Real data

The [earlier experiment](EXPERIMENT.md) used source-derived records that stayed local and are not published; `research/sources/` holds source status only. Source policies in `ingest/policy.py` mark all seven triaged websites as awaiting a recheck and grant no action.

## Personal data

The shipped data holds no contact details or personal destinations. Redaction for imported text is pattern based: it can miss a bare personal name or a spelled-out phone number. Check any file before importing or sharing it.
