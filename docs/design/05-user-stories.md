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

Cost breakdown belongs in Detail kost. "What if I go to the office more often" belongs in Simpanan. Neither is a page.

## Rules for every page

- The unit is a **building**, with its room types inside.
- The main price is rent plus electricity. The advertised rent sits beside it.
- Budget and price never include travel: everyone travels differently, and we have no accurate routes yet. A destination adds the straight-line distance, and nothing more.
- An estimate is marked with ±. A missing fact the renter needs reads "Tanya pemilik".
- No caveats. The screen says what a figure is ("Sewa dan listrik"), never what it leaves out.
- Only kosts with a checked position are published, so every count matches the map.
- No evidence, claims, confidence, sources of extraction or review states. The link to the original ad stays, because that is where the renter makes contact.
- A destination is optional. Without one, no distance appears.
- Interface text is Indonesian.

## Page 0: Mulai

**Story.** As someone opening the app for the first time, I want to answer three short questions, so that the first map I see is already about me.

1. **Mau ke mana tiap hari?** A place, a station or an area, or "Belum tahu". It comes first because it decides which part of the map to load.
2. **Budget sebulan berapa?** A slider with a live count. The figure covers rent and electricity, not travel.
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

- As a renter with a budget, I want electricity counted and the distance shown beside the price, so that a cheap room far away does not mislead me.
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

**Status:** story proposed 27 December 2026, waiting for approval.

**Story.** As someone who found a kost that looks right, I want to see the room, the monthly cost and the house rules in one place, so that I can decide whether to contact the owner.

**Opens from** a pin card, the list or a shared link. On a phone it covers the map; on a desktop it takes the place of the list and the map stays. Back returns to the same map position, filters and list position.

### What the person does

1. **Looks.** Photos first, large, swiped sideways. Name, type of kost, area and distance to their destination sit right under them.
2. **Picks a room.** Each room type shows its price and whether it is available. Choosing one changes the price, the facilities and the photo. A building with one room type skips this.
3. **Sees whether it is worth a visit.** See "Layak disurvei?" below.
4. **Checks the cost.** Rent, electricity and the monthly total. Deposit and minimum stay appear when the ad states them.
5. **Checks daily life.** Facilities in the room, shared facilities, then the rules people get caught by: gate hours, guests, couples, pets, smoking.
6. **Checks the surroundings.** A small map with the nearest station, busway stop, minimarket, laundry, clinic and mall, in metres.
7. **Acts.** A bar that stays at the bottom: monthly cost, heart, and "Hubungi pemilik", which opens the original ad.

### Layak disurvei?

**Story.** As someone who has wasted days surveying kosts that turned out nothing like their ad, I want to know what the photos do not show before I leave the house, so that I only visit the ones worth the trip.

One block, right under the room choice. It opens with a verdict, "Layak disurvei", "Tanya dulu" or "Cari yang lain", and the reasons in plain words. There is no score out of 100: a number would hide the reason.

| Part | Question it answers | Where it comes from |
|---|---|---|
| Harga | Is it fair for what you get? | Our data: the median of comparable kosts nearby |
| Di dalam kamar | What is in the room at this price? | Our data: the ad |
| Fasilitas umum | What is shared? | Our data: the ad |
| Hasil survei | Was it like the ad? | Our users, after their visit; free text is read by a decision model as it arrives |
| Kata penghuni | What do people who lived there say? | Open: see "Google reviews" below |

- **The verdict uses the first four.** Google reviews stay out of it unless Google agrees in writing.
- **A price far below comparable kosts is not praise.** It becomes "Tanya dulu", with what to ask.
- **A part we know nothing about does not appear.**

**Google reviews.** Reading them live with a model solves storage, not the rest. The Google Maps Platform terms (section 3.2.3) also forbid creating content from Google Maps content, using the service in a listings or directory service, and using it with or near a non-Google map. Ours is all three. Until Google agrees, the page carries a plain link that opens the kost on Google Maps.

**Hasil survei** is the part nobody else has. A few days after someone taps "Hubungi pemilik", the app asks once: "Jadi survei ke sini?" One tap says "Sesuai iklan" or "Ada yang beda", then what: ukuran kamar, lembap atau bau, bising, air, panas, kamar mandi, fasilitas umum, sekitar. No typing needed. The next visitor sees "3 dari 4 orang bilang sesuai iklan. Yang beda: air kecil."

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
- **No photo:** the map takes the top.
- **The ad is gone:** the kost leaves the app at the next refresh; an old link opens the map around it.

### Done when

- Cost, availability and rules are found without opening the original ad.
- Nothing on the page repeats, warns or explains itself.
- Opening it from the map feels instant: the text is there at once, photos follow.

### What the data supports today

Of the 138 published buildings, how many ads mention it:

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
- Google Maps: of ten kosts looked up by hand, four were found with certainty, all with a rating. Kosts with generic names are hard to match, and a wrong match is worse than none.
- Google returns at most five reviews per place and charges USD 25 per 1,000 detail views with reviews, after 1,000 free each month (price list of 16 December 2026).
- Reading reviews live is fast enough. On 286 real Indonesian guest reviews of budget hotels (HoASA test set, human labels, six kinds of complaint), jev-1.14.0 caught 279 of 298 complaints with 93 false alarms at a 0.5 cut-off; median 225 ms per review. Most false alarms were cleanliness (40) and service (28). Kost reviews are untested.
- ScaleDown classify-1 could not be tested on 27 December 2026: every request timed out or failed.
- Hasil survei starts empty, and needs a small online service to store the answers. The app has none today.
- Facilities and rules are still plain ad text. They have to be sorted into fixed items before this page can show them.
- The saved pages hold more photos than the one we use. Collection has to store the building's own set and leave out photos of neighbouring listings.
- Owners' phone numbers are removed on purpose, so contact goes through the original ad.

## Page 3: Simpanan

Written after page 2 is approved.
