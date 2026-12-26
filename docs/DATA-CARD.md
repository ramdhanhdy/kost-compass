# Data card

Every dataset in this repository is invented (`data_kind: synthetic`). The live app uses real ads, described [below](#real-listings), which are not included here. No dataset in this repository is a sample of the Jakarta kost market, and none may be used to estimate prices, supply or model accuracy on real listings.

## Demo: `examples/demo/`

| Item | Content |
|---|---|
| Offers | Three rooms, A, B and C, with short Indonesian snippets and separate facts the snippets leave out |
| Scenarios | The same renter with 20 and 4 travel days |
| Source | The acceptance fixture of the build handoff (`golden-scenario.json`), including travel times and fares |
| Purpose | Show the ledger, the gates, the unknown-cost threshold and the change of order |

The fixture gives round trips, which are split evenly into two legs. A's Rp200.000 electricity is a renter assumption.

## Replay: `examples/demo/replay/`

| Item | Count |
|---|---|
| Offers | 12 from two inputs: the 3 demo rows in `examples/demo/offers.jsonl` and 9 more in `examples/demo/replay/offers.jsonl` |
| Evaluation cases | 50 |
| Candidate pairs for matching | 10 |
| Scenarios | 3 (4, 12 and 20 travel days) |
| Answer files | 2, from systems called `simulated-a` and `simulated-b` that do not exist |

The answers, confidences and failures in the answer files were written by hand for the fixture; no model was called. Metrics computed from them test the evaluation code and nothing else.

## Pilot: `examples/pilot/`

| Item | Content |
|---|---|
| Texts | 49 short listing texts from 46 kosts, plus 12 claim packets for summaries |
| Expected values | Written with the texts by the coding agent and frozen before the first model call. Not human labels |
| Answers | Stored rules output, and ScaleDown and Jev answers recorded from real calls |
| Known bias | The author had seen the rules and the list of hard cases; hard cases are overrepresented |

The published pilot sent only these texts to outside providers. A later run on real ads is described below.

## Real listings

| Item | Content |
|---|---|
| Collected | 198 ads in South Jakarta on 26 December 2026, once |
| After joining duplicates | 189 rooms: Mamikos 41, Infokost 40, Pinhome 40, SewaKost 40, Rukita 28 |
| Usable price | 183 rooms; 35 of those prices had no stated period and are read as monthly |
| Location | Property point 68, address point 31, district only 89, none 1 |
| Private copy | Saved pages and redacted text, on the owner's computer |
| Public copy | Name, district, price, link, distances to ten landmarks rounded to 0.1 km, and the short phrases each value came from |
| Left out of the public copy | Full ad text, photos, phone numbers, addresses and map points |

The sample is what the sites' South Jakarta pages showed that day. It is not representative. No site gave permission; publishing the reduced copy was the owner's decision. A kost name can include its owner's name.

The redacted ad texts were also sent to ScaleDown on 26 and 27 December 2026. The answers were used to find errors in the rules; see the [report](experiments/scaledown-real-ads.md). ScaleDown's retention period is not documented.

The [earlier experiment](EXPERIMENT.md) used source-derived records that stayed local and are not published; `research/sources/` holds source status only. Source policies in `ingest/policy.py` mark all seven triaged websites as awaiting a recheck and grant no action. The collection for the live app was run outside this package and does not change those entries.

## Personal data

The shipped data holds no contact details or personal destinations. Redaction for imported text is pattern based: it can miss a bare personal name or a spelled-out phone number. Check any file before importing or sharing it.
