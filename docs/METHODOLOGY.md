# Method

## Comparison

Exact definitions are in [CONTRACTS.md](CONTRACTS.md), section 4.

- **Ledger.** Month by month: rent (with a confirmed promotion applied to its months), other charges and travel. Refundable deposits are cash held, not expense. Money is integer rupiah.
- **Monthly cost** is the ordinary month: promotions removed, at the chosen number of travel days (`office_days_per_month` in the data).
- **Unknown is not zero.** A missing charge keeps the total unknown; only a known minimum is shown. A minimum above a limit proves failure; a minimum under it does not prove the offer fits.
- **Gates** run before sorting: budget, cash at move-in, commitment, required facilities, evidence age, commute time, advertised availability. A proven failure excludes; otherwise an unresolved gate means review.
- **Order** of eligible offers: recurring cost, then round-trip minutes, then offer ID. Stay average and fastest commute can be chosen instead. There is no weighted score.
- **Thresholds.** The budget limit for one unknown cost is the budget minus every known recurring cost. The attendance tie between two offers is solved exactly; in the demo A and B tie at 10 travel days on monthly cost and at 6⅔ on the six-month average.

## Evidence

A claim records a value, its status and where it came from: a character span in the redacted text, or a JSON pointer or row and column in structured data. Span checks refuse a quote that is not literally there.

Three things are kept apart:

- **Evidence conflict.** Claims that disagree are all kept and marked conflicting; the `Detail iklan` screen shows them.
- **Normalized charge.** The comparison reads the offer's charges and facts, not its claims. One marked conflicting stays unresolved unless a scenario assumption fills it; if a gate depends on it, the offer goes to review, unless a proven failure already excludes it. Import refuses a full bundle whose rent or promotional rent reads observed or inferred while its claims disagree; other fields are not cross-checked this way.
- **Review decision.** A record that a reviewer accepted, rejected or corrected a claim. It changes neither the claim, the charge nor the comparison.

## Collected ads

- **Rent** is taken only from the price box. On whole ads the text rules often took a guest fee, such as "+50 Ribu/hari", for the rent.
- **Period.** A price without a stated period is read as monthly and marked inferred.
- **First-month promotions** are kept apart from the ordinary rent.
- **Same building.** Nine Rukita ads were joined to an ad on another site when the distinctive words of the name matched and the points were under 250 metres apart.
- **Location.** 68 rooms have a property point, 31 an address point and 89 only a district; one has none. A repeated city or district centre is never treated as a building.
- **Travel** is an estimate: straight line times 1.3, 3 minutes per km plus 5 minutes, and a fare per km with a minimum. The figures are in `ingest/listings.py` and are assumptions, not measurements.

## Evaluation

`kost-compass evaluate --manifest <file> --offline` reads a manifest that lists every input with its digest, replays the stored outputs and computes the metrics. A wrong digest, a split leak, mixed synthetic and real records or a missing stored result stops the run.

- The main endpoint is exact ordinary rent and billing period.
- Failed or invalid outputs count as wrong.
- Paired differences use 2,000 seeded bootstrap resamples over property groups.
- A metric with no measurement or a zero denominator is reported as unavailable with the reason.
- False affordability counts every offer a method presents as fitting the budget.
- Regret needs verified facts for every candidate in a scenario.

In the demo replay the providers are invented, so their scores, times and costs describe no real system.

### Pilot

The ScaleDown pilot froze its texts and expected values, then ran rules and ScaleDown on the same inputs, and Jev on the three questions it shares. Settings, results and limits are in the [pilot report](experiments/scaledown-pilot.md).

## Not done

- Human annotation and a held-out real benchmark.
- A general language model baseline.
- Blinded judgment of summaries or renter choices.
- Accuracy of the rules on real ads, and its effect on the shortlist.
- Measured precision and recall for entity matching on labeled real pairs.
- Simulation of uncertain costs; the sensitivity grid moves each stated range to its ends instead.
