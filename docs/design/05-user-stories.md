# User Stories

The screens are redesigned from zero. Nothing from the first interface carries over.
Pages are settled one at a time: story, mockup, approval, then the next page.

## Who it is for

**Main person.** Has a new job, project or campus in Jakarta. Has a monthly budget and a move-in date, knows the destination but not the neighbourhoods, and searches mostly on a phone.

**Also served.** Someone moving without a fixed destination, who starts from an area and a budget.

**What they do today.** Open several listing sites, meet the same room twice, find out late that it is full, and work out electricity and travel costs by hand.

## Pages

1. **Cari**: which kosts fit me, and where are they?
2. **Detail kost**: is this one right, and what will I really pay?
3. **Simpanan**: which of my favourites do I contact first?

Cost breakdown belongs in Detail kost. "What if I go to the office more often" belongs in Simpanan. Neither is a page.

## Rules for every page

- The unit is a **building**, with its room types inside.
- The main price is the estimated monthly cost. The advertised rent sits beside it.
- An estimate is marked "perkiraan". A missing fact reads "Tanya pemilik".
- No evidence, claims, confidence, sources of extraction or review states. The link to the original ad stays, because that is where the renter makes contact.
- A destination is optional. Without one, no travel time or travel cost appears anywhere.
- Interface text is Indonesian.

## Page 1: Cari

Story approved 27 December 2026. Mockup: `sketches/01-cari` (`build.py` fills `src.html` from the warehouse).

**Story.** As someone about to move, I want to see on a map which kosts fit my budget and my trip, so that I leave with a few worth opening.

**Opens on** the map and results. There is no landing page or form to complete first.

### What the person does

1. **Says where.** One search box takes an office, campus, station or area, or they drop a pin. A place gives travel time; an area only moves the map.
2. **Says the limits.** Monthly budget, and who will live there (putra, putri, campur). Everything else is under Filter.
3. **Looks.** Pins show the monthly cost. The list shows the same buildings. Moving the map updates the list.
4. **Peeks.** Tapping a pin opens a small card: photo, name, monthly cost, travel time, rooms available. The map stays where it was.
5. **Saves or opens.** A heart saves without leaving. Tapping the card opens Detail kost, and Back returns to the same map position and filters.

### Smaller stories

- As a renter with a budget, I want electricity and travel counted, so that a cheap room far away does not mislead me.
- As a commuter, I want to choose how I travel and how many days a month, so that the travel cost is mine.
- As someone without a vehicle, I want kosts within walking distance of a station or busway stop.
- As a renter in a hurry, I want full buildings hidden, and to show them if I choose.
- As a woman looking for a kost putri, I want to choose once and never see a kost putra again.

### States

- **First visit:** South Jakarta, all available kosts, no travel figures.
- **Nothing fits:** name the limit that removes the most and offer to loosen it, with the number of kosts it brings back.
- **No map position:** 60 of 444 rooms. Listed under "Lokasi belum pasti", never pinned.
- **Availability unknown:** shown below the available ones, marked "Tanya ketersediaan".
- **Phone:** map on top, list as a sheet pulled up over it.

### Done when

- A first-time visitor reaches a saved kost without instructions.
- Budget, resident and destination can each be changed without leaving the page.
- The number of results is always visible and matches the pins plus the unlocated list.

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
- Photos are shown, linked from the original ad. Decided: they help the renter and the person who posted. 155 of 183 buildings have one; collection still has to store the link, and the app's image rule has to allow it.
- Travel time is estimated from distance, so the choices are motorcycle, ride-hailing and car. Public transport waits for real routes.
- Searching for a place by name needs a place-search service. Today only coordinates work.

## Page 2: Detail kost

Written after page 1 is approved.

## Page 3: Simpanan

Written after page 2 is approved.
