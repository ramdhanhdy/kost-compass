# Walkthrough

Start `kost-compass demo --offline` and open <http://127.0.0.1:8000/>. The rooms and prices are invented. The [live app](https://kost-compass.vercel.app) has the same screens with real ads, plus filters, and shows travel only after you choose a destination.

## 1. Compare

![Comparison screen, dark theme](screenshots/bandingkan-1440.png)

| Where on the screen | What it is |
|---|---|
| Large headline, top left | The answer for the current assumptions: room B costs Rp200.000 less per month than A |
| Slider, top right | Travel days per month. Move it to 4 and the rooms re-rank: A leads |
| `Syarat` row | The active limits. `Ubah` opens the form |
| Counts above the cards | `Sesuai` (fits), `Perlu dicek` (needs checking), `Tidak sesuai` (does not fit) |
| The three cards | Monthly cost, cash at move-in, round trip, ordinary rent and data date. The tick on each bar is the budget |
| Room C, lower part | The electricity limit that would still fit the budget, and a field for your own estimate |
| Bottom buttons | Compare selected rooms side by side, cost against time, export the result as JSON |

Try: type `150000` as C's electricity. C becomes cheapest, under your assumption; the stored offer stays unknown.

The same screen in the [light theme](screenshots/bandingkan-1440-light.png) (header toggle or system setting) and on a [phone](screenshots/bandingkan-360.png).

## 2. Cost breakdown (`Rincian biaya`)

![Cost ledger for room C](screenshots/biaya-1440.png)

First month, ordinary month and six-month total side by side, then each line with its origin: recorded (`Tercatat`), calculated (`Dihitung`), assumed or unknown. The deposit is shown apart from expense because it is held, not spent. [Phone view](screenshots/biaya-360.png).

## 3. Travel (`Perjalanan`)

![Monthly cost against travel days, crossing at 10 days](screenshots/perubahan-1440.png)

The thick line marks the cheapest room at each number of travel days; A and B cross at 10 days. C is a dashed known minimum. The list below shows the order for each range: above 20 days A exceeds the budget. A folded table gives the same numbers. [Phone view](screenshots/perubahan-360.png).

## 4. Ad details (`Detail iklan`)

![Listing text with cited spans beside the values](screenshots/bukti-1440.png)

The highlighted spans in the listing text produced the numbered values beside it. The other values point into the structured demo files. A suggested question for the owner can be copied; nothing is sent. [Phone view](screenshots/bukti-360.png).

## 5. Evaluation (`Evaluasi`)

![Evaluation screen with its pending message](screenshots/evaluasi-1440.png)

The demo has no labeled real ads, so no performance figure is shown. [Phone view](screenshots/evaluasi-360.png).

## Tighten a limit

In `Ubah`, set the round-trip limit to 60 minutes: A is excluded. Set the cash at move-in limit to Rp2.500.000: B and C are excluded, since both need Rp2.600.000.
