# ScaleDown as a second reader on real ads

Run on 26 and 27 December 2026, on the 198 collected South Jakarta ads behind the live app. No person has labeled these ads, so this report gives no accuracy figure for either reader.

## Result

- **The run found errors in the app's text rules.** Following its disagreements led to corrected facts in 33 of 189 rooms.
- **ScaleDown's answers are not shown as facts.** A value enters the app only when a rule can cite the phrase it came from.
- **ScaleDown did not replace the rules.** It found a rent in 22 of the 183 rooms with a usable price, and it answered some questions the ad says nothing about.

## The run

| Measure | Value |
|---|---|
| Ads | 198, which are 189 rooms after joining duplicates |
| Extraction | 172 answers accepted, 26 refused because a quote did not match the ad |
| Classification | 198 answers accepted, five questions each |
| Requests | 429, of which 33 failed (26 timeouts, 7 without a response) and were retried |
| Median time per successful request | 25 s for extraction, 23 s for classification |
| Duration | 2 h 55 min, one request at a time |
| Counted cost | USD 0.21, of which USD 0.04 is for successful requests and the rest is reserved for failed ones. Not an invoice. |

## How the answers were used

1. Compare each classification with the value the app already had.
2. Read the ad wherever they differed. The coding agent did this reading, not a human annotator.
3. Where the app was wrong, change the rule and add a test with invented text.
4. Run the new rules on every ad and check each changed value against its quoted phrase.

## What was corrected

| Fact | Rooms with a stated answer, before | After | Example of a missed or misread phrase |
|---|---|---|---|
| Electricity | 81 | 90 | "Token masing-masing kamar", "Electricity included" |
| Water | 17 | 22 | "Listrik dan air: Termasuk" |
| Bathroom | 96 | 104 | "Km mandi DALAM", "K.Mandi Luar" |
| Deposit | 42 | 47 | "Deposit (refundable) Rp 500.000" |
| Minimum stay | 40 | 42 | "Min. kos 3 bln" |
| Vacancy | 3, all wrong | 6 | "Tersedia 5 kamar kosong" |

Four kinds of plain errors were also fixed:

- Three rooms were marked full because of "Full Size Bed" or "Full Furnished".
- One deposit of "Rp1.5jt" was read as Rp15,000,000 instead of Rp1,500,000.
- Two rooms showed the site's one-month minimum although the owner wrote three months. The app now keeps the longer one, marks it as inferred and cites both.
- One room was listed with a private bathroom although the ad offers a choice of inside or outside.

The deposit and minimum-stay errors came from ScaleDown's extracted quotes and from reading the ads around them. The false "full" marks came from its classification.

## Where ScaleDown was unreliable

- **Electricity:** for 12 rooms it answered "paid separately" although the ad never mentions electricity. Its confidence was between 0.38 and 0.84, below the 0.9 threshold.
- **Vacancy:** with confidence of at least 0.9, it answered "available" for 16 rooms. Six clearly state a vacancy. The others use general wording, such as "Tersedia ruang jemur" (a drying area is available).

For electricity and bathrooms, all 16 answers with confidence of at least 0.9 that filled a gap were supported by the ad. One of them, a private bathroom, is still unknown in the app because no simple rule covers its wording.

## Limits

- The rules were corrected on these same ads. Their agreement with ScaleDown afterwards says nothing about new ads.
- Errors that both readers share stay hidden.
- One city area, one day, five sites.
- The answers and ad texts are private and are not in this repository.
