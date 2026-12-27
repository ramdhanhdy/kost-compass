# Contracts

**Contract version 1.0, frozen.** The records live in `src/kost_compass/contracts/` (`base`, `enums`, `offers`, `scenarios`, `providers`, `store`, `boundary`), which uses only the standard library. The entry points below are the only calls one part of the project makes into another.

- Names, required parameters, return types, JSON keys and enum values do not change without a decision by the coordinator.
- The owner of a function may add keyword-only parameters that have a default.
- All examples here are invented. Examples marked *shortened* leave out list items, not keys.

## 1. Rules for every record

| Topic | Rule |
|---|---|
| Building | Records are frozen dataclasses with keyword arguments. They accept Python values or their JSON form and validate themselves. |
| Changing | `dataclasses.replace(record, field=value)`. The copy is validated again. |
| JSON | `X.from_dict`, `X.from_json`, `x.to_dict`, `x.to_json`. `to_json` is canonical: sorted keys, compact, UTF-8. Unknown keys, repeated keys, NaN and Infinity are errors. |
| Money | Nonnegative `int` rupiah. Bools, floats and strings are rejected. Rounding is for stored averages and display only. |
| Missing | `null` is unknown. It is never zero and never improves a result. |
| Time | Timestamps need an offset and are stored in UTC. The app shows Asia/Jakarta. Dates are `YYYY-MM-DD`. |
| Provider cost | `Decimal`, written as a JSON string. |
| Synthetic data | `data_kind` is `synthetic` or `real` and travels into every result. |
| Clock | Domain code never reads the clock. The caller passes `Scenario.as_of` or a `now` argument. |

`ContractError` is a `ValueError`. Its `errors` tuple holds one `FieldError(path, code, message)` per problem. Paths look like `offer.charges[0].amount_idr`; `parse_offers` puts `line[2].` in front. Messages are English developer text. The app maps codes to Indonesian.

```json
{"path": "offer.charges[0].amount_idr", "code": "out_of_range", "message": "must be at least 0"}
```

Digests are `sha256:` and 64 hex digits:

- `text_digest(text)` covers the exact text. Text spans use it.
- `file_digest(data)` covers a UTF-8 text file with CRLF read as LF, so Windows and Linux checkouts agree. Structured evidence and manifests use it.

## 2. Offers

`offers.jsonl` holds one `OfferBundle` per line. A bundle carries the offer and everything needed to assess and explain it. Read it with `read_offers(path)` or `parse_offers(text)`.

| Key | Content |
|---|---|
| `offer` | `OfferVersion`: charges, billing interval, minimum commitment, advertised availability |
| `observations` | One or more `Observation`; `offer.observation_id` names the current one |
| `property`, `room_type`, `location` | Nullable. An offer without a resolved room stands alone. |
| `routes` | `Route` per destination and mode, with separate outbound and return legs |
| `claims` | `Claim` records with evidence |
| `texts` | `RedactedText` that may be displayed. Leave out a text that may not be. |

### Status

| `EvidenceStatus` | Value | Needs |
|---|---|---|
| `observed`, `inferred` | present | at least one claim ID |
| `user_assumed` | present | an assumption ID |
| `unknown` | null | nothing; claims may explain what is known |
| `conflicting` | null | both competing claims stay in `claims`, each with its own value |
| `not_applicable` | null | nothing |

Renter assumptions belong in the scenario. A bundle containing `user_assumed` is rejected, so a stored observation cannot be overwritten by a guess.

### Charges

| `treatment` | `amount_idr` | Meaning |
|---|---|---|
| `payable` | amount or null | Owed. Null is unknown. |
| `included` | null | Adds zero. `included_in` names the parent charge. |
| `capped` | null or the excess | Included up to the limit in `conditions`. The excess is unknown until someone supplies it. |
| `free` | 0 | The source states there is no such charge. |
| `not_applicable` | null | Irrelevant to this room. |

- **Bounded costs:** leave `amount_idr` null and set `amount_min_idr`, `amount_max_idr` or both.
- **`rent`** is the ordinary price. **`promo_rent`** replaces it in months `from_month` to `to_month` when `promo_eligibility` is `confirmed`. Ordinary rent still covers those months in the record, so an ineligible renter has a price. A null `to_month` on a promotion means its length is unknown.
- **`cadence`:** `monthly`; `per_interval` (rent only, the amount for one whole billing interval, such as a year); `per_office_day`; `one_time`.
- **`due_at`:** `signing` puts a one-time charge, or the first billing interval of a rent, in signing cash. `during_month` is paid in its own month. `unknown` leaves signing cash unresolved.
- **Billing interval:** monthly rent with a three-month interval means three months are paid at signing.
- **A category with no charge record is unknown**, not absent, when it is in `Scenario.required_charges`. The default is rent, deposit, electricity and other.

```json Charge
{"charge_id": "chg-C-electricity", "offer_version": 1, "category": "electricity", "treatment": "payable", "amount_idr": null, "cadence": "monthly", "due_at": "during_month", "status": "unknown", "claim_ids": ["clm-C-electricity"]}
```

### Evidence

Text offsets are zero-based, half-open Unicode character positions in `RedactedText.text`. `verify_span(ref, text)` returns the cited characters or raises. A bundle checks every span whose text it carries. Structured evidence names a document, its digest and either a JSON pointer or a row and column. Never write a quote for a derived fact.

```json Claim
{"claim_id": "clm-C-rent", "observation_id": "obs-C-1", "subject_id": "C", "field": "rent_ordinary", "raw_value": "Sewa 2,1 jt/bln", "normalized_value": 2100000, "unit": "idr_per_month", "status": "observed", "method": "rule", "evidence_ref": {"kind": "text_span", "sha256": "sha256:0e67744ce330859cd06694c311af1e9e8987dfae08766022e841e0f23a8f77ec", "text_id": "text-C-1", "start": 0, "end": 15, "quote": "Sewa 2,1 jt/bln"}}
```

`bound: at_least` marks prices such as "Mulai 1,5 juta"; they are never an exact rent. `scope_label` keeps a room name such as "deluxe" until it is resolved.

## 3. Scenario

Read it with `read_scenario(path)`. `examples/demo/office20.json` is a complete example. A null limit switches its gate off. `scenario_hash` covers every field; compute it once per comparison.

`office_days_per_month` sets the ordinary month. Optional `office_days_by_month` needs one count per month of the stay and drives the monthly ledger. `schedule` returns the counts in use.

An `Assumption` sets one value for this renter:

- With an `offer_id` it replaces the value for that offer, whatever was observed.
- With `offer_id` null it is shared: it fills only values that are unresolved. An offer-specific assumption wins.
- A shared `charge.amount_idr` must lie within the charge's known minimum and maximum, limits included. Outside them it is not applied and the cost stays unresolved, so a shared guess cannot undercut an observed minimum. An offer-specific amount may replace the bounds.
- For `charge.*`, `key` is a charge ID or a category. A charge ID wins. An offer-specific category that matches several charges is always an error with code `ambiguous_assumption`. A shared category that matches several is that error only when at least one of them is unresolved, before any assumption is applied, for the field being set; otherwise it has nothing to fill and is ignored.
- A category with no charge record that is required or given an amount gets one charge, unknown until an amount is set. Its timing depends on the category:
  - `rent`: monthly, first due at `signing`.
  - `deposit`: one-time, due at `signing`, with unknown refundability.
  - `setup_fee`: one-time, due at `signing`, not refundable. It counts in signing cash and once in the total for the stay, never in the recurring cost.
  - `promo_rent`: only an offer-specific amount creates it, as monthly rent first due at `signing` with unknown eligibility and length. A shared amount, or listing it in `required_charges`, never creates a promotion. A shared amount can still fill an unresolved price of a promotion the offer has.
  - Every other category: monthly, due `during_month`.
- When no route matches, assumptions for all four `route.*` fields together form one with quality `user_estimate`. Fewer than four leave the commute unknown.
- Assumptions about offers that are not being compared are ignored.

```json Assumption
{"assumption_id": "asm-C-electricity", "offer_id": "C", "field": "charge.amount_idr", "key": "electricity", "value": 150000, "created_at": "2026-12-26T05:00:00+00:00", "note": "Perkiraan penyewa (simulasi)"}
```

## 4. Decision package

`kost_compass.decision` exports four pure functions: no database, network, file or clock.

```python
def compare_offers(offers: Sequence[OfferBundle], scenario: Scenario) -> ComparisonResult

def attendance_tie(left: OfferBundle, right: OfferBundle, scenario: Scenario) -> AttendanceTie

def unknown_cost_threshold(offer: OfferBundle, scenario: Scenario, *,
                           against: OfferBundle | None = None) -> CostThreshold | None

def sensitivity_grid(offers: Sequence[OfferBundle], scenario: Scenario, *,
                     office_days: Sequence[int],
                     assumption_sets: Sequence[Sequence[Assumption]] = ((),)) -> tuple[SensitivityPoint, ...]
```

`compare_offers` raises `ContractError` for repeated offer IDs (`duplicate_id`), for synthetic and real offers together (`mixed_data_kinds`) and for `ambiguous_assumption`. The result is `synthetic` when the offers or the scenario are. An empty offer list gives four empty groups.

### Groups

Every input offer is in exactly one group.

| Group | Content | Order |
|---|---|---|
| `eligible` | No active gate failed or is unresolved, and the objective is known | By objective |
| `unranked` | Eligible, but the objective is unknown; carries `objective_missing` | Offer ID |
| `review` | No proven failure, at least one active gate unresolved | Known minimum, then offer ID |
| `excluded` | At least one proven failure, even if something else is unknown | Offer ID |

| Objective | Sort keys |
|---|---|
| `recurring` | Recurring cost, round-trip minutes, offer ID |
| `horizon_average` | Total for the stay plus `beyond_stay_idr`, round-trip minutes, offer ID |
| `fastest_commute` | Round-trip minutes, recurring cost, offer ID |

An unknown secondary key sorts after every known one. `pareto_offer_ids` lists the members of `eligible`, in that order, that no other eligible offer dominates. It compares total for the stay plus `beyond_stay_idr` with round-trip minutes; an offer missing either is in neither Pareto list. `dominated` has one entry per dominated offer, naming the first undominated offer that beats it.

### Amounts

| Field | Definition |
|---|---|
| `recurring_idr` | The ordinary month: the last month of the stay with promotions removed, at `office_days_per_month`. Rent, other monthly charges and travel. |
| `horizon_total_idr` | Expense for months 1 to `stay_months`, with nonrefundable one-time charges. Refundable deposits are excluded. |
| `horizon_average_idr` | Total divided by months, rounded half up. Display only; use the total for comparison. |
| `due_at_signing_idr` | Everything due at signing, refundable deposit included |
| `refundable_deposit_idr` | Cash held and returned. Null while an amount or its refundability is unknown. |
| `beyond_stay_idr` | Unavoidable rent committed or prepaid after the stay |
| `months[].cash_out_idr` | Cash paid in that month after signing. Signing payments are not repeated. |
| `*_known_min_idr` | Sum of known amounts and known lower bounds. Equals the total when the total is known. |

For month-to-month billing, `due_at_signing_idr` plus all `cash_out_idr` equals `horizon_total_idr` plus `refundable_deposit_idr`. Prepaid rent after the stay is the only other difference.

Rent billed per interval is divided exactly. Gates and sorting use the exact value; the stored integer is rounded half up.

### Gates

`gates` has one entry per gate, and one per required facility. A gate that was not requested is `disabled`. For an amount with a known minimum and maximum:

- minimum above the limit is `fail`;
- maximum at or below the limit is `pass`;
- anything else is `unknown`, or `conflict` when the cause is conflicting evidence.

| Gate | Active when | Notes |
|---|---|---|
| `recurring_budget` | `recurring_budget_idr` is set | Equal to the limit passes |
| `move_in_cash` | `move_in_limit_idr` is set | Unknown monthly bills do not affect it |
| `commitment` | `max_commitment_months` is set, or a known term exceeds the stay | The term is the longer of minimum commitment and billing interval. If it exceeds the stay and no maximum was set, the outcome is `unknown` with `commitment_beyond_stay`: the renter must accept it. |
| `facility` | listed in `must_have` | `present: false` fails, null is unknown |
| `freshness` | `max_evidence_age_days` is set | Age of the current observation at `as_of`. A future observation is unknown. |
| `commute_time` | `max_roundtrip_minutes` is set | Applies on any schedule with an office day. With no office days it passes without a route. If one leg is missing and the known leg alone is above the limit, it fails, because the missing leg cannot be negative. Otherwise a missing leg is unknown. |
| `availability` | `require_advertised_available` is true | Advertised `full` fails |

The route is the one matching the scenario's destination and mode. If several match, the latest `retrieved_at` wins, then the lowest `route_id`. If none matches, travel cost is unknown unless the month has no office days. A `travel_pass` replaces the per-trip cost of the legs it covers. It is still owed in a month with no office days when `payable_at_zero_days` is true. `straight_line_km` is labeled context only.

### Thresholds

`budget_threshold_idr` is the recurring budget minus every known recurring cost, rounded down. It is the largest unknown monthly cost that still fits. It is null when recurring cost is known, no budget is set or the offer is excluded. With several unknown costs, `budget_threshold_kind` is `combined` and the amount is their shared allowance. A lower bound of the unknown cost is not subtracted.

`unknown_cost_threshold` returns the same figure when `against` is omitted, with `inclusive` true. With `against`, it returns the recurring cost at which the two offers tie, with `inclusive` false: the offer is cheaper only below it. It returns null when nothing is unknown, no nonnegative amount works or the other offer's cost is unknown.

`attendance_tie` uses the scenario's objective: `recurring` or `horizon_average`; `fastest_commute` is a `ContractError`. It varies one constant attendance and ignores `office_days_by_month`. `days` is an exact `Fraction`. `in_range` means between 0 and 31. `parallel` means the cost gap never changes, `identical` that there is no gap, `unresolved` that a cost is unknown.

`sensitivity_grid` returns one point for each attendance and assumption set: attendance in the outer loop, in the given order. Each set is added to the scenario's assumptions and replaces one with the same target. It also ignores `office_days_by_month`.

### Fixed display text

- Threshold: `Batas listrik agar sesuai anggaran Rp360.000/bulan`
- Next action: `Tanyakan biaya listrik bulanan`

`format_idr(360000)` gives `Rp360.000`. Every `Reason.message` is ready to show in Indonesian. `reasons` explains the group; `flags` is information that does not change it.

### Assessment example

Offer C at 20 office days, *shortened*: `ordinary_lines`, `signing_lines`, `months` and `gates` show one item each.

```json Assessment
{
  "scenario_hash": "sha256:759c7a6939b75e793ab857f9afb2b9c314415ad45ad582791a72cb74c28245cc",
  "offer_id": "C",
  "offer_version": 1,
  "status": "review",
  "recurring_idr": null,
  "recurring_known_min_idr": 2340000,
  "due_at_signing_idr": 2600000,
  "due_at_signing_known_min_idr": 2600000,
  "stay_months": 6,
  "horizon_total_idr": null,
  "horizon_known_min_idr": 14040000,
  "horizon_average_idr": null,
  "refundable_deposit_idr": 500000,
  "beyond_stay_idr": 0,
  "commitment_months": 1,
  "commute": {"route_id": "route-C", "mode": "mixed", "quality": "user_estimate", "roundtrip_minutes": 40, "roundtrip_cost_idr": 12000, "monthly_minutes": 800, "monthly_cost_idr": 240000, "straight_line_km": null},
  "ordinary_lines": [{"category": "electricity", "amount_idr": null, "status": "unknown", "formula": "monthly charge", "charge_id": "chg-C-electricity", "claim_ids": ["clm-C-electricity"], "assumption_ids": []}],
  "signing_lines": [{"category": "deposit", "amount_idr": 500000, "status": "observed", "formula": "refundable deposit", "charge_id": "chg-C-deposit", "claim_ids": ["clm-C-deposit", "clm-C-refundable"], "assumption_ids": []}],
  "months": [{"month": 1, "office_days": 20, "expense_idr": null, "expense_known_min_idr": 2340000, "cash_out_idr": null, "lines": [{"category": "travel", "amount_idr": 240000, "status": "observed", "formula": "20 days x 12000 per round trip", "charge_id": null, "claim_ids": ["clm-C-trip-cost"], "assumption_ids": []}]}],
  "gates": [{"gate": "recurring_budget", "outcome": "unknown", "item": null, "observed": null, "limit": 2700000}],
  "reasons": [{"code": "cost_unknown", "message": "Biaya listrik bulanan belum diketahui", "gate": "recurring_budget", "item": "electricity", "amount_idr": null}],
  "flags": [],
  "unknown_costs": [{"item": "chg-C-electricity", "category": "electricity", "cadence": "monthly", "status": "unknown", "min_idr": null, "max_idr": null}],
  "budget_threshold_idr": 360000,
  "budget_threshold_kind": "single",
  "budget_threshold_text": "Batas listrik agar sesuai anggaran Rp360.000/bulan",
  "next_question": {"item": "electricity", "action": "Tanyakan biaya listrik bulanan", "question": "Untuk kamar tipe ini, berapa rata-rata biaya listrik per bulan dan apakah ada biaya minimum?"},
  "claim_ids": ["clm-C-rent", "clm-C-electricity"],
  "assumption_ids": [],
  "service_versions": {"decision": "1.0"}
}
```

### Other results

```json AttendanceTie
{"objective": "recurring", "left_offer_id": "A", "right_offer_id": "B", "kind": "crossing", "days_numerator": 10, "days_denominator": 1, "in_range": true, "cheaper_below": "A", "cheaper_above": "B"}
```

```json CostThreshold
{"offer_id": "C", "against_offer_id": "B", "kind": "single", "items": ["chg-C-electricity"], "amount_idr": 160000, "inclusive": false, "text": "Jika listrik di bawah Rp160.000 per bulan, C lebih murah dari B."}
```

```json SensitivityPoint
{"office_days_per_month": 4, "assumptions": [], "recurring_idr": {"A": 2220000, "B": 2340000, "C": null}, "eligible": ["A", "B"], "unranked": [], "review": ["C"], "excluded": []}
```

## 5. `compare` output

`kost-compass compare --input <offers.jsonl> --scenario <scenario.json> --output <file>` writes `ComparisonResult.to_dict()` as UTF-8 JSON. Each list item in the four groups is a full `Assessment`, so these minimum keys are always there:

- `scenario_hash`
- `eligible[].offer_id`, `eligible[].recurring_idr`
- `review[].offer_id`, `review[].recurring_idr`, `review[].budget_threshold_idr`
- `excluded[].offer_id`, `excluded[].reasons`

`recurring_idr` in `review` is null while a cost is unknown. An offer in review for another reason, such as an unknown bathroom, keeps its known cost and has a null threshold.

The demo at 20 office days, *shortened* to the minimum keys of each assessment:

```json
{
  "contract_version": "1.0",
  "data_kind": "synthetic",
  "scenario_id": "demo-office20",
  "scenario_hash": "sha256:759c7a6939b75e793ab857f9afb2b9c314415ad45ad582791a72cb74c28245cc",
  "objective": "recurring",
  "eligible": [{"offer_id": "B", "recurring_idr": 2500000}, {"offer_id": "A", "recurring_idr": 2700000}],
  "unranked": [],
  "review": [{"offer_id": "C", "recurring_idr": null, "budget_threshold_idr": 360000}],
  "excluded": [],
  "pareto_offer_ids": ["B"],
  "dominated": [{"offer_id": "A", "by_offer_id": "B", "saves_idr": 1600000, "saves_minutes": 50}],
  "assumptions_applied": [{"assumption_id": "asm-A-electricity", "offer_id": "A", "field": "charge.amount_idr", "key": "electricity", "value": 200000, "created_at": "2026-12-26T03:00:00+00:00", "note": "Perkiraan penyewa untuk listrik kamar A (simulasi)"}]
}
```

An item in `excluded` carries reasons like this one:

```json Reason
{"code": "commute_too_long", "message": "Perjalanan pulang-pergi 80 menit, batas 60 menit", "gate": "commute_time", "item": null, "amount_idr": null}
```

## 6. Evidence tasks

A provider implements the `Provider` protocol in `contracts/providers.py`:

```python
def info(self, task: Task) -> ProviderInfo
def run(self, request: TaskRequest) -> EvidenceResult      # one attempt, never raises for a provider failure
```

`kost_compass.evidence.pipeline` exports the only call other packages use:

```python
def run_task(request: TaskRequest, provider: Provider, *, store: Store | None = None,
             offline: bool = False, max_attempts: int = 3) -> EvidenceResult
```

- **Replay first:** when `store` holds a result for `replay_key(request, provider.info(task))`, it is returned with `delivery: cached_replay` and its original timings and usage. New `succeeded` and `invalid` results are saved there.
- **Offline:** a provider whose `endpoint` is null is local and may run. Any other provider is not called; a missing replay returns `status: terminal` with error `cache_miss`.
- **Retries:** only `retryable` results are tried again. `attempts` counts all of them.
- **Status:** `succeeded`; `retryable` for timeouts, throttling and outages that ran out of attempts; `invalid` for output that failed validation, always with `review_required`; `denied` for authorization, policy or cost limits; `terminal` for the rest.
- **Payload:** `claims` for `extract`, `classifications` for `classify`, `summary` for `summarize`. Only a successful result carries one. No claims is a valid extraction.
- **Labels:** `CLASSIFICATION_LABELS` lists the allowed labels per question. Adapters map provider values to them.
- **Usage:** null means not reported. Local rules cost `"0"` with `cost_basis: local`.

```json EvidenceResult
{
  "contract_version": "1.0",
  "task": "classify",
  "input_id": "text-C-1",
  "input_digest": "sha256:4dd14c1ab58ec0508e6bbdb0347955bab670aac9504f81bb7c390802471b8663",
  "replay_key": "sha256:c9f4b26b61e2b52ffa6e20057fe190203a5bdb50f3d0b2daae026b7053876dc7",
  "provider": {"provider": "rules", "model": null, "model_version": null, "endpoint": null, "prompt_version": "rules-1", "prompt_digest": "sha256:c17c460c1d60592b84dc63cf48d489e4237ea05226e4876609dd3918617d502f", "schema_digest": "sha256:6f6150d77e1e6d8c6360638e4761edebbd140830e7d4dbce46c32ec3568b9e6e", "settings": {}},
  "status": "succeeded",
  "delivery": "local",
  "attempts": 1,
  "started_at": "2026-12-26T05:00:00+00:00",
  "elapsed_ms": 1,
  "usage": {"input_tokens": null, "output_tokens": null, "cost": "0", "currency": "USD", "cost_basis": "local", "billing_uncertain": false},
  "claims": [],
  "classifications": [{"field": "electricity", "label": "separate", "confidence": null, "probabilities": null, "review_required": false, "evidence_ref": {"kind": "text_span", "sha256": "sha256:0e67744ce330859cd06694c311af1e9e8987dfae08766022e841e0f23a8f77ec", "text_id": "text-C-1", "start": 17, "end": 38, "quote": "Listrik token sendiri"}}],
  "summary": null,
  "review_required": false,
  "raw_artifact_ref": null,
  "error": null
}
```

## 7. Store

```python
from kost_compass.store import open_store

def open_store(path: Path | None = None) -> Store          # None keeps everything in memory
```

`Store` in `contracts/store.py` gives every signature. It is a context manager. Each write is one transaction.

| Methods | Behavior |
|---|---|
| `put_policy`, `get_policy` | Latest policy per source. Earlier policy versions are kept. |
| `record_sighting` | Identity is the source ID plus `source_offer_key`. Same price and terms (IDs, evidence links and versions ignored) gives `unchanged`. A difference gives `new_version`; the store assigns the number with `with_version`. The version in the bundle is not trusted. A known observation ID with other content is a `ContractError` with code `immutable_observation`. A known key under another offer ID is `identity_conflict`. |
| `get_offer`, `list_offers`, `offer_history` | Latest version unless one is named; one latest version per offer, by offer ID; all versions, oldest first |
| `purge_observation` | Deletes an observation, its derived records and cached results; returns deleted counts by kind |
| `save_scenario`, `get_scenario` | Versions are immutable. A repeated version with other content raises `StaleVersionError`. |
| `set_override`, `reset_override`, `list_overrides` | Overrides for one scenario ID. A new one for the same target replaces the active one. Reset is recorded, not deleted, and returns false if nothing was active. The caller merges active overrides into `Scenario.assumptions`, replacing any with the same target. |
| `claim_version`, `add_review`, `list_reviews` | A claim starts at version 1. `add_review` returns the new version, or raises `StaleVersionError` when `claim_version` in the decision is not current. |
| `add_edge`, `list_edges` | Append-only matching history |
| `save_run`, `get_run` | Insert or update by run ID |
| `enqueue_work`, `claim_work`, `finish_work`, `list_work` | Repeated keys are ignored; `enqueue_work` returns how many were added. `claim_work` atomically takes one item that is `queued`, `retryable` or `running` with an expired lease, and counts the attempt. |
| `put_replay`, `get_replay` | Stores only `succeeded` and `invalid` results, by `replay_key`. A miss raises `ReplayMissError`. |

```json Sighting
{"offer_id": "C", "version": 2, "outcome": "new_version", "observation_added": true}
```

## 8. Web app

```python
from kost_compass.web import start

def start(host: str, port: int, offline: bool) -> None
```

`start` blocks until it is stopped, prints the address and how to stop, and uses an in-memory store filled from the demo files when `offline` is true. Offline mode makes no outbound call. Importing `kost_compass.web` must work without the `web` extra; `start` then raises `ImportError` with the install command. `kost-compass demo --offline --port N` calls `start('127.0.0.1', N, True)`.

`GET /health` returns at least:

```json
{"status": "ok", "version": "0.1.0", "offline": true, "data_kind": "synthetic"}
```

## 9. Evaluation

```python
from kost_compass.research.evaluation import run_manifest

def run_manifest(manifest: Path, *, offline: bool, output_dir: Path | None = None) -> EvaluationReport
```

Paths in the manifest are relative to the manifest file. Every input has a `file_digest`; a mismatch, split leakage or mixed data kinds raises `ContractError`. A missing replay raises `ReplayMissError`; there is no network fallback. With `output_dir` null nothing is written, and `tables` and `charts` are empty. Otherwise they map a name to a path relative to `output_dir`.

The command exits 0 when a report is produced, even if metrics are unavailable. It exits 2 on `ContractError`, `ReplayMissError` or `OSError`.

These manifest keys are fixed. The evaluation package may add more.

```json
{
  "manifest_version": "1.0",
  "manifest_id": "demo-replay",
  "data_kind": "synthetic",
  "seed": 20261226,
  "bootstrap_resamples": 2000,
  "inputs": [{"role": "offers", "path": "offers.jsonl", "sha256": "sha256:ae16af5dd4adc6726fcb7151aa72bfa3cb54780fe06e17243b03d5f576fcdb0c"}]
}
```

A `Metric` without a value says why. A zero denominator never produces a number.

```json EvaluationReport
{
  "contract_version": "1.0",
  "manifest_id": "demo-replay",
  "manifest_digest": "sha256:c17c460c1d60592b84dc63cf48d489e4237ea05226e4876609dd3918617d502f",
  "data_kind": "synthetic",
  "label": "Synthetic replay, not a measured result",
  "metrics": [{"name": "false_affordability", "value": null, "unit": "share", "numerator": 0, "denominator": 0, "groups": null, "ci_low": null, "ci_high": null, "unavailable_reason": "No independently verified costs"}],
  "tables": {},
  "charts": {},
  "limitations": ["All offers are invented."]
}
```

## 10. Demo files

| File | Content |
|---|---|
| `examples/demo/golden-scenario.json` | Copy of the acceptance fixture. Never edit it. |
| `examples/demo/offers.jsonl` | Offers A, B and C as bundles |
| `examples/demo/office20.json`, `office04.json` | The same renter with 20 and 4 office days |
| `examples/demo/snippets/A.txt`, `B.txt`, `C.txt` | Invented listing text, one line without a final newline |
| `examples/demo/snippets/facts.json` | Invented facts the text leaves out, such as the private bathroom |

A's Rp200,000 electricity is an assumption in both scenario files. The offer itself says electricity is separate and its amount unknown. The fixture gives round trips, so each route splits them evenly between the two legs.

## 11. Choices beyond the handoff

| Choice | Reason |
|---|---|
| A commitment longer than the stay goes to review until the renter sets a maximum | Otherwise a yearly contract could rank first on its monthly equivalent |
| An offer that passes its gates but lacks the chosen objective is in `unranked` | It is neither excluded nor waiting for a gate |
| File digests ignore CRLF | Git changes line endings on Windows and would break evidence links |
| A category without a charge record is unknown | A listing that omits electricity must not look cheaper |
| Raw labels from ScaleDown, Jev or another provider never leave their adapter | Results stay comparable across providers |
