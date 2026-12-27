# 0004: The public app is static and searches on the phone

**Status:** accepted, 27 December 2026.

## Decision

`kost-compass publish` writes the checked offers to one file, `app/public/listings.json`, with the value of each room, and the photos, facilities, rules and value of each kost to its own small file, loaded when someone opens it. The app in `app/` (TypeScript, Svelte, Leaflet) loads that file and does all filtering, sorting and cost sums in the browser. PostGIS, dbt and Python stay behind the scenes. No request reaches them.

## Why

Measured with 183 buildings and 444 rooms:

| Step | Time |
|---|---:|
| PostGIS query near an office | 1.3 ms |
| The search API around it | 440 ms |
| The same filter in the browser, phone slowed four times | 1 ms |

The delay was our own request handling, so a faster language or database would have kept most of it. The file is 22 KB compressed.

## Result

Slowed processor (4x), 1.6 Mbps, 150 ms delay, empty cache:

| | First mockup | Now |
|---|---:|---:|
| Filter change until the list answers | 380 ms | 51 to 60 ms |
| First screen visible | 0.8 s | 0.7 to 0.9 s |
| Map and photos after finishing the questions | not applicable | already there |
| Map and photos after skipping at once | 5.2 s after opening | 1.9 s after the tap |

## Limits

- The file suits a few thousand buildings. Past that, split it by area.
- Finding any address by name needs a place-search service.
- The map images come from Esri's public server. Check its terms, or move to another provider, before a public launch.
