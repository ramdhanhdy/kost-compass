# ADR 0003: Vendor-Agnostic Two-Tier Routing & Shadow Benchmarking (Rules, Custom Scripts & External APIs)

- **Status:** Accepted
- **Date:** 2026-12-27

## Context

Indonesian kost listings mix structured UI widgets (price boxes, spec badges, map pins) with free-form owner descriptions full of abbreviations (`km dlm`, `token masing2`, `min. kos 3 bln`, `1.5jt`). Empirical testing on 49 pilot texts ([`scaledown-pilot.md`](../experiments/scaledown-pilot.md)) and 198 real South Jakarta ads ([`scaledown-real-ads.md`](../experiments/scaledown-real-ads.md)) established four facts:

1. **Ordinary rent from free text is unsafe:** Free text mixes monthly room rent with daily rates, guest surcharges, deposits, and sibling room prices. Structured price boxes are authoritative.
2. **Local rules/scripts are instant and free on known patterns, brittle on novel phrasing:** Deterministic rules run in <1 ms at $0 cost, but missed 33 real-room facts until a model reader surfaced the unfamiliar wording.
3. **External APIs have varying latency, failure modes, and strengths across tasks:** ScaleDown currently handles initial scraping/extraction experiments, but exhibited ~23–25 s median latency, ~8% retryable failures, and unanchored answers on silent electricity or general-wording vacancy. Over time, the platform needs to test, mix, or swap providers per layer:
   - **Acquisition / Web Discovery:** ScaleDown scraping vs. **Exa** vs. **Parallel Search** vs. **custom self-hosted Python crawlers** (`requests` / `Playwright`).
   - **Extraction & Classification:** ScaleDown vs. Exa / Parallel structured extract vs. general LLMs vs. **custom local scripts / classifiers**.
   - **Summarization:** External LLMs vs. deterministic claim-grounded templates (`Summary.from_template = True`).
4. **Benchmarking must not pollute live user data:** Running candidate providers head-to-head on real listings requires storing all candidate outputs side-by-side without letting unvetted "shadow" providers create false conflicts in live offers.

## Decision

Adopt a **Vendor-Agnostic Provider Architecture** across both **Acquisition** and **Evidence (`extract`, `classify`, `summarize`)**, with **Active vs. Shadow Routing** for continuous benchmarking:

1. **Pluggable Acquisition Backends (`AcquisitionBackend`):**
   - Every raw capture records `acquisition_provider` (e.g., `custom_http`, `custom_playwright`, `scaledown`, `exa`, `parallel`), `payload_format`, `fetch_elapsed_ms`, and `acquisition_cost_usd`.
   - Web/search API backends (such as Exa or Parallel Search) pass through the same `SourceUnpacker` validation contract so any backend that strips hydration coordinates or flattens price boxes is measured objectively before promotion.

2. **Two-Tier Pluggable Evidence Router (`Provider` Protocol):**
   - Preserve the frozen [`Provider`](../../src/kost_compass/contracts/providers.py) protocol across `Task.EXTRACT`, `Task.CLASSIFY`, and `Task.SUMMARIZE`, where custom local scripts (`endpoint = None`, `cost = "0"`, `delivery = "local"`) and remote APIs share the exact same `EvidenceResult` envelope and `replay_key`.
   - **Tier 1 — Local Deterministic Scripts/Rules (Synchronous, 100% coverage, $0):** Runs on every unique `text_sha256` first. As custom scripts mature, individual fields or tasks can graduate entirely to Tier 1 with Tier 2 disabled.
   - **Tier 2 — Configurable Gap-Only Provider Router (Asynchronous, Cached):** Dispatches per-task/per-field requests to the configured provider (`scaledown`, `exa`, `parallel`, general LLM, or custom ML script) **only when**:
     1. A configured high-impact field (`electricity_billing`, `deposit`, `minimum_commitment`, `private_bathroom`) remains `unknown` after Tier 1 (or a `summarize` task is requested on verified claims).
     2. Normalized body text length is >= 80 characters and `has_instructions(text)` is `False`.
     3. `replay_key` (`text_sha256 + provider_info`) is not already cached in `raw.evidence_runs`.
     4. Run and daily USD spend are below configured provider budget caps.
   - **Hard Safety Invariants (All Providers):** External/AI text providers are never authoritative for `rent_ordinary`, and unanchored `availability` classification remains disabled unless backed by an explicit room-vacancy span.

3. **Active Serving vs. Shadow Benchmark Isolation:**
   - Remove hardcoded provider SQL enums in `raw`; log every execution envelope in `raw.evidence_runs` alongside `raw.extracted_claims` and `raw.extracted_summaries`.
   - Control production promotion via `seed_active_provider_routing` (`task, field, tier -> active_provider, active_version`).
   - `int_claims__reconciled` reads **only** claims matching `seed_active_provider_routing` when building `marts.fct_active_offers`. Any additional provider run on the same inputs (`exa`, `parallel`, `custom_v2`) is stored in `raw` as **shadow benchmark data** with zero effect on live offers.

4. **Per-Claim Salvage, Conflict Preservation & Two-Level Benchmarking:**
   - Validate extraction claims **per individual claim** (`verify_span` + `span_amounts`) and validate summaries via `check_summary` (ensuring summaries never invent IDR amounts outside given claims).
   - Within active serving providers, disagreeing valid claims become `status = 'conflicting'` (routed to `review`).
   - Materialize `marts.fct_benchmark_acquisition` (comparing scrapers/search APIs on valid room recall, coordinate/price-box preservation, latency, and `$ / 1,000 valid rooms`) and export `ReplayRow` slices from `raw.evidence_runs` directly into `kost-compass evaluate` (paired bootstrap CIs, McNemar p-values, span F1, summary support, and `$ / 1,000 valid extractions`).

## Consequences

- **Positive:** Zero vendor lock-in—switching from ScaleDown to Exa, Parallel Search, or a 100% custom local Python script is a routing configuration change rather than a schema or dbt rewrite; enables statistically rigorous head-to-head bake-offs on real collected data.
- **Trade-off:** Requires maintaining `seed_active_provider_routing` and recording full `EvidenceResult` run telemetry (`raw.evidence_runs`) alongside unpacked claims/summaries.
