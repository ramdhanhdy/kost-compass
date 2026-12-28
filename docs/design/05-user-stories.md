# User Stories

The screens are redesigned from zero. Nothing from the first interface carries over.
Pages are settled one at a time: story, mockup, approval, then the next page.

## Who it is for

**Main person.** Has a new job, project or campus in Jakarta. Has a monthly budget and a move-in date, knows the destination but not the neighbourhoods, and searches mostly on a phone.

**Also served.** Someone moving without a fixed destination, who starts from an area and a budget.

**What they do today.** Open several listing sites, meet the same room twice, find out late that it is full, and work out electricity and travel costs by hand.

## Pages

0. **Mulai**: where do I go, what can I pay, who is it for? (first visit only)
1. **Cari**: which kosts fit me, and where are they?
2. **Detail kost**: is this one right, and what will I really pay?
3. **Simpanan**: which of my favourites do I contact first?

Cost breakdown belongs in Detail kost. It is not a page.

## Rules for every page

- The unit is a **building**, with its room types inside.
- The price is the rent in the ad, with nothing added. "Termasuk listrik" shows only when the ad says so; people already assume it is not included, so the usual case gets no label.
- Budget and price never include travel: everyone travels differently, and we have no accurate routes yet. A destination adds the straight-line distance, and nothing more.
- An estimate is marked with ±. A missing fact the renter needs reads "Tanya pemilik".
- No caveats. The screen says what a figure is, never what it leaves out.
- Only kosts with a checked position are published, so every count matches the map.
- No evidence, claims, confidence, sources of extraction or review states. The link to the original ad stays, because that is where the renter makes contact.
- A destination is optional. Without one, no distance appears.
- Interface text is Indonesian.

## Page 0: Mulai

**Story.** As someone opening the app for the first time, I want to answer three short questions, so that the first map I see is already about me.

1. **Mau ke mana tiap hari?** A place, a station or an area, or "Belum tahu". It comes first because it decides which part of the map to load.
2. **Budget sebulan berapa?** A slider with a live count. It is compared with the advertised rent.
3. **Kost untuk siapa?** Putri, putra, campur; none chosen means all.

- One question per screen. A day passes from morning to dusk over a row of kosts, and the lit windows are the share of kosts that match.
- "Lewati" is always there. Nothing waits on purpose.
- Someone who returns goes straight to the map with their last answers. A shared kost link (`?kost=ID`) skips the questions.
- The map and first photos load behind the questions, from the first answer on.

## Page 1: Cari

Story approved 27 December 2026. Built in `app/`; the first mockup is in `sketches/01-cari`.

**Story.** As someone about to move, I want to see on a map which kosts fit my budget and my trip, so that I leave with a few worth opening.

**Opens on** the map and results, after the questions on a first visit.

### What the person does

1. **Says where.** One search box takes an office, campus, station or area, or they drop a pin. A place gives the distance; an area only moves the map.
2. **Says the limits.** Monthly budget, and who will live there (putra, putri, campur). Everything else is under Filter.
3. **Looks.** Pins show the monthly cost. The list shows the same buildings. Moving the map updates the list.
4. **Peeks.** Tapping a pin opens a small card: photo, name, monthly cost, distance, rooms available. The map stays where it was.
5. **Saves or opens.** A heart saves without leaving. Tapping the card opens Detail kost, and Back returns to the same map position and filters.

### Smaller stories

- As a renter with a budget, I want the distance shown beside the price, so that a cheap room far away does not mislead me.
- As someone without a vehicle, I want kosts within walking distance of a station or busway stop.
- As a renter in a hurry, I want full buildings hidden, and to show them if I choose.
- As a woman looking for a kost putri, I want to choose once and never see a kost putra again.

### States

- **First visit:** South Jakarta, all available kosts, no distances.
- **Nothing fits:** name the limit that removes the most and offer to loosen it, with the number of kosts it brings back.
- **Availability unknown:** shown below the available ones, marked "Tanya ketersediaan".
- **Phone:** map on top, list as a sheet pulled up over it.

### Done when

- A first-time visitor reaches a saved kost without instructions.
- Budget, resident and destination can each be changed without leaving the page.
- The number of results is always visible: all matches, and how many are in view.

### What the data supports today

| Fact | Rooms with it, of 444 |
|---|---:|
| Map position, distance to station and minimarket | 384 |
| Resident type | 398 |
| Private bathroom, yes or no | 372 |
| Electricity terms | 301 |
| Minimum stay | 60 |
| Deposit | 32 |

- Deposit and minimum stay are too rare to filter by. They belong in Detail kost.
- Photos are shown, linked from the original ad. Decided: they help the renter and the person who posted. 137 of the 138 published buildings have one.
- Travel time and cost wait for real routes. When we have them, they are an optional figure the renter sets up, still outside the budget.
- Searching for a place by name needs a place-search service. Today only coordinates work.

## Page 2: Detail kost

**Status:** approved and built, 27 December 2026.

**Story.** As someone who found a kost that looks right, I want to see the room, the monthly cost and the house rules in one place, so that I can decide whether to contact the owner.

**Opens from** a pin card, the list or a shared link. It is its own page on phone and desktop, with no map on it. Back returns to the same map position, filters and list position.

### What the person does

1. **Looks.** Photos first, large, swiped sideways. Name, type of kost, area and distance to their destination sit right under them.
2. **Picks a room.** Each room type shows its price and whether it is available. Choosing one changes the price, the facilities and the photo. A building with one room type skips this.
3. **Sees whether it is worth a visit.** See "Nilai kost" below.
4. **Checks the cost.** The rent. Deposit and minimum stay appear when the ad states them.
5. **Checks daily life.** Facilities in the room, shared facilities, then the rules people get caught by: gate hours, guests, couples, pets, smoking.
6. **Checks the surroundings.** A list with the nearest station, busway stop, minimarket, laundry, clinic and mall, in metres.
7. **Acts.** A bar that stays at the bottom: monthly cost, heart, and "Hubungi pemilik", which opens the original ad.

### Nilai kost

**Story.** As someone who has wasted days surveying kosts that turned out nothing like their ad, I want one value that also counts how others rated it, so that I only visit the ones worth the trip.

One block, right under the room choice: a value out of 100, then the reasons in plain words, the strongest first. It is our own recommendation, worked out behind the scenes. Review text never appears word for word.

| Part | Weight | Where it comes from |
|---|---:|---|
| Rating | 20 | The kost's star rating on Google Maps and the number of reviews behind it |
| Harga | 40 | The median of comparable kosts within 2.5 km, or 5 km when fewer than five are that close |
| Fasilitas kamar | 20 | The ad |
| Fasilitas umum | 20 | The ad |

- **Rating.** It counts as if five more people had given 4.5, so a 5.0 from one person moves the value less than a 4.7 from eighty. An unknown number of reviews is read as one.
- **Harga.** The score is best at 25% below comparable kosts and slides back to neutral at 40% below: far below is not a plus by itself. It adds a question to the message for the owner.
- **A missing part is left out** and the other weights are scaled up. Without a rating the value still works. Price is the exception: with fewer than five comparable kosts it counts as neutral, so that facilities alone cannot reach 100.
- **Too little said.** When an ad names fewer than four of the twelve main facilities there is no value: the page says "Info belum cukup", keeps the Google rating, and the message asks the owner what the kost has. A low number would judge the ad, not the kost. Approved 28 December 2026.
- **A rating below 3 from at least three people caps the value at 50.** Good facilities must not hide what guests warn about; one or two people are not enough to condemn a kost.
- **Words.** 75 and up "Layak disurvei", 55 to 74 "Cukup layak", below 55 "Pikir dua kali".
- **Comparable** means the same private bathroom and AC. Room size and kitchens are not compared yet, so a studio looks expensive beside plain rooms.
- **When it runs.** After each refresh. Ratings and reviews are looked up weekly, each kost at most once a month.
- **Matching.** The Google place must have the kost's own name. In doubt, no match. A match more than 500 m from our pin means the pin is wrong, and the kost is not published until that is fixed.
- **No survey.** The app never asks renters to report back.

### Yang perlu dicek saat survei

**Status:** approved and built, 27 December 2026.

**Story.** As someone about to visit a kost, I want to know what earlier guests complained about, so that I check exactly that while I am there.

Right under Nilai kost, only when there is something to check. Each kind of complaint becomes one thing to do ("Nyalakan keran dan shower"), with the number of complaints and the month of the latest. It covers reviews of the last three years, most mentioned first. It does not change the value: the rating already does.

### Asking the owner


What the ad does not state is not listed as missing. It becomes a short message, ready to copy: "Halo, kamar Queen A masih tersedia? Depositnya berapa, dan minimal sewa berapa bulan?" It only asks what we do not know, and asks for a short video of what photos skip: the bathroom with the tap running, the window, the corridor and the street in front.

### Smaller stories

- As a couple, I want to see at once whether we may live there.
- As someone who comes home late, I want to see the gate hours before I fall for the photos.
- As someone choosing with family, I want to send a link that opens this kost directly.
- As someone looking at a full kost, I want two or three similar ones nearby, so that I do not have to start over.

### States

- **Full:** marked beside the price; similar kosts nearby take the place of "Hubungi pemilik".
- **Availability unknown:** the message asks it first.
- **No photo:** the name and price take the top.
- **The ad is gone:** the kost leaves the app at the next refresh; an old link opens the map around it.

### Done when

- Cost, availability and rules are found without opening the original ad.
- Nothing on the page repeats, warns or explains itself.
- Opening it from the map feels instant: the text is there at once, photos follow.

### What the data supports today

Counted on the first 138 published buildings; there are 275 since SewaKost was added on 27 December 2026.

| Fact | Buildings |
|---|---:|
| Distance to station, busway, minimarket, laundry, clinic, mall | 138 |
| Private bathroom, yes or no | 127 |
| Bed, AC, room size, parking, wifi, kitchen | 104 to 117 |
| Gate hours, guest rules | about 93 |
| Couples, laundry | 68 to 78 |
| Pets, smoking | 50 to 58 |
| Minimum stay | 44 |
| Deposit amount | 23 |
| More than one room type | 44 |

- Fair price: 81 of 138 buildings have at least five comparable kosts within 2.5 km (same private bathroom and AC). More listings raise this.
- Google Maps rating: all 138 buildings were looked up on 27 December 2026. 69 matched by name and position, 61 have a rating, 15 of those are exactly 5.0 and 7 are below 4. Kosts with generic names have none.
- Later that day the SewaKost ads were looked up by the name their owner filled in, not the headline: 107 of 261 published kosts now have a rating. About one in six SewaKost pins that could be checked was more than 500 m off.
- Exa's place pages (`exa.ai/library/place`) and a general web search filled 15 more, each confirmed on Google Maps the same day: 161 of 385 published kosts have a rating. Most of the rest are not on Google under a recognisable name.
- Both also give the number of reviews, known for 151 of the 161. 54 kosts are rated exactly 5.0, and 27 of those have three reviews or fewer. Exa equals the Google Maps rating for 47 of 97 kosts and is within 0.2 for 82, so it finds places and Google Maps supplies the number.
- The web search returns up to five reviews per place: 138 rated kosts have some text. Exa's own place pages carry none.
- Pins are now checked against the street written in the ad, and corrected when that street is short enough to place the kost on.
- Google returns at most five reviews per place and charges USD 25 per 1,000 detail views with reviews, after 1,000 free each month (price list of 16 December 2026).
- Reading reviews live is fast enough. On 286 real Indonesian guest reviews of budget hotels (HoASA test set, human labels, six kinds of complaint), jev-1.14.0 caught 279 of 298 complaints with 93 false alarms at a 0.5 cut-off; median 225 ms per review. Most false alarms were cleanliness (40) and service (28). Kost reviews are untested.
- Reviews need a Google Maps Platform key with billing on. Google hides reviews from visitors who are not signed in, its free demo key excludes them, and no public dataset found covers Jakarta kosts.
- Google's terms (section 3.2.3) forbid creating content from its reviews and using them in a listings service, with no exemption for non-commercial apps. The owner accepts this risk. If Google cuts access, the review part drops out and the rest keeps working.
- ScaleDown classify-1 could not be tested on 27 December 2026: every request timed out or failed.
- Facilities, rules, room size and photos are sorted into fixed items when a page is read (`ingest/details.py`). Rukita and Infokost store them as ticked boxes; for the other sites they are read from the ad text.
- Each kost has its own set of photos. Photos of neighbouring listings on the same page are left out.
- Owners' phone numbers are removed on purpose, so contact goes through the original ad.

## Page 3: Simpanan

**Status:** approved and built, 27 December 2026.

**Story.** As someone who liked five kosts that cost about the same, I want to see which one to contact first and how they really differ, so that I do not reopen every ad or spend a day visiting the wrong ones.

**Opens from** the heart button in Cari. It is its own page. Back returns to the same map and list.

### What the person does

1. **Sees who to contact first.** Four groups in this order: "Hubungi dulu", "Cadangan" (Nilai kost below 55), "Sudah dihubungi", "Penuh". In the first group "Layak disurvei" comes before "Cukup layak". Within the same verdict, a room that is available comes before one that has to be asked about, then the highest Nilai kost.
2. **Reads why.** Each card shows the monthly cost, distance, availability, Nilai kost and its strongest reason. The cheapest, the nearest and the highest value among kosts that are not full carry that word.
3. **Compares.** "Bandingkan" puts every saved kost side by side, without picking them first. Only what differs gets a row; what is the same everywhere is one line at the bottom. The best cost, distance and value stand out. The names stay in view while scrolling down.
4. **Sees which choices are really left.** Above the table, one bar per kost that still has a room, best on top. It opens on Nilai kost and can be switched to price or distance, one measure at a time. A saved kost is "Kalah dari ..." when another saved one is no farther, no dearer and no lower in Nilai kost, and does not lose AC, an own bathroom or included electricity. The rest are "Pilihan terkuat", in full green, except that a Nilai kost below 55 is never called strong, however cheap. One kost that is not saved yet joins the bars, in black, when it does the same to at least one of the strongest saved ones, has a room available, scores 75 or more, and leaves at most one main facility unmentioned. A dot chart of distance against price was tried first and dropped: reading two axes at once is too hard for most people. There is no cumulative line, because the values of different kosts do not add up to a total.
5. **Contacts.** "Hubungi pemilik" opens the same ready message as Detail kost. Opening the ad from there moves the kost to "Sudah dihubungi". A tick on the card does the same, and undoes it.
6. **Keeps the answer.** A contacted kost has one line for notes, such as the deposit or the visit day. The note also shows in the comparison.
7. **Drops one.** Tapping the heart removes it, with "Urungkan" for a few seconds.

### Smaller stories

- As someone who saved one room type, I want that room's price and facilities here, not the cheapest one in the building.
- As someone choosing with family, I want to send all my saved kosts in one link.
- As someone planning visits, I want to see only my saved kosts on the map.
- As someone who comes back after a week, I want to see what changed: "Turun Rp200 rb", "Sekarang penuh", "Iklannya sudah tidak ada".

### States

- **Nothing saved:** one line on how to save, and a button back to the search.
- **One saved:** no comparison and no "Termurah".
- **Fewer than two saved kosts with a room:** the table without the bars.
- **The ad is gone:** the kost stays with its name and last price until the person removes it. Saving therefore keeps the name, room, cost and availability, not only the id.
- **A shared link:** shows the sender's kosts without touching the visitor's own; "Simpan semua" adds them.

### Done when

- With six saved kosts, the first one to contact and the reason are visible without scrolling or opening an ad.
- The comparison never repeats a fact that is the same for all.
- Nothing saved disappears without the person removing it.

### What the data supports today

- Every fact on the page already exists for Detail kost. Nothing new has to be collected.
- Saved kosts, notes and ticks stay in the browser of that phone. There is no account; the shared link also carries the list to another device, without the notes.
- One room per kost is kept. The heart in Detail kost belongs to the chosen room; keeping another room replaces it and the note stays.
- Changes since saving need no price history on our side: the page compares what was kept with today's file.
