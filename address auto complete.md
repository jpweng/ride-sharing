# Address autocomplete / geocoding options (for place input, e.g. "Bern → Zurich")

Research note for the ride-sharing app's location input fields (proposing/requesting a ride from a
specific place). The requirement: as the user types, return candidate addresses/places; once selected,
resolve to coordinates (lat/lon) to feed into ride matching and, eventually, into public-transport
trip-planning integration.

## Option 1: Google Places Autocomplete (New)

- Very polished typeahead, huge global coverage, good fuzzy/typo matching, handles cross-border addresses
  natively (e.g. Basel-area German streets, Geneva-area French streets).
- Session-based billing: all keystroke requests during one typing session are bundled under a session
  token, terminated by a Place Details (or Address Validation) call that resolves the choice to
  coordinates.
- Pricing (2026): ~$2.83 per 1,000 Autocomplete sessions; Place Details "Essentials" tier (geometry only,
  cheaper) or fuller tiers if more fields are needed (~$5/1,000 at low volume, decreasing at scale).
  ~10,000 free requests/month across these SKUs.
- Requires a Google Cloud billing account + API key management, and Google Maps Platform ToS constraints
  apply to how results can be displayed (e.g. pairing with a Google basemap in some flows).

Docs: [Autocomplete (New) session pricing](https://developers.google.com/maps/documentation/places/web-service/session-pricing),
[Places API usage & billing](https://developers.google.com/maps/documentation/places/web-service/usage-and-billing),
[Google Maps Platform pricing](https://developers.google.com/maps/billing-and-pricing/pricing)

## Option 2: geo.admin.ch Search API (Swiss federal geoportal) — chosen for MVP

- Official, free, no API key required. Built on the same authoritative Swiss data (SwissNames, the
  federal building address register / BADAC) as the rest of the Swiss geo-data ecosystem.
- Supports location search across addresses, communes, geographic names — suitable for
  address-autocomplete-style typeahead.
- Switzerland-only coverage — no matches just across the border (Annemasse near Geneva, Lörrach near
  Basel, etc.), which is a real gap for carpooling in border regions.
- Zero cost at any volume, no vendor billing risk, keeps address queries (personal location data) on
  Swiss federal infrastructure rather than a US provider — relevant for nLPD/data-residency posture.
- **Verified live** (2026-09-21, from this environment): `GET
  https://api3.geo.admin.ch/rest/services/api/SearchServer?searchText=Bahnhofstrasse+Bern&type=locations&origins=address&limit=8&sr=4326`
  returns `results[].attrs` with `label` (HTML, e.g. `"Südbahnhofstrasse 2 <b>3007 Bern</b>"`), `lat`,
  `lon` (plain floats, WGS84, present regardless of the `sr` param — no reprojection needed), and
  `detail`. CORS is wide open (`access-control-allow-origin: *`), so it can be called directly from the
  browser, the same way this app already calls Nominatim for reverse geocoding in `app.js`.

Docs: [Search | *.geo.admin.ch](https://docs.geo.admin.ch/access-data/search.html),
[geo.admin.ch API overview](https://www.geo.admin.ch/en/programming-interface-api)

## Option 3: Mapbox Search Box / Geocoding API

- Middle ground: covers Switzerland and neighboring countries (handles cross-border addresses), generally
  cheaper than Google, generous free tier, less restrictive ToS (no requirement to pair with a specific
  basemap).
- Reasonable choice if cross-border coverage matters but Google lock-in is undesirable.

## Option 4: Self-hosted OSM (Photon / Nominatim)

- Zero marginal cost, full control, no vendor dependency — but requires hosting and maintaining the
  search index yourself.
- The public Nominatim instance's usage policy explicitly forbids autocomplete-as-you-type traffic at
  real volume; only viable self-hosted.
- Swiss OSM address coverage is decent but not as authoritative as the federal registry.

## Recommendation

Start the MVP on **geo.admin.ch**: free, no setup/auth, official Swiss address data, and a strong fit for
a Swiss-first app (data-residency angle included). Bring in Mapbox (or Google, if the polish/global
coverage is worth the cost and ToS constraints) later if/when cross-border addresses near the
French/German/Italian/Austrian borders or a more polished typeahead widget become a real requirement —
this would layer on top of, not replace, geo.admin.ch for domestic addresses.

## Implementation (done)

Added client-side address autocomplete to the existing "place name" text fields (origin/destination, in
both "Post a Drive" and "Request a Ride"), as an addition alongside the existing "Pick on map" flow — not
a replacement, since map-click stays useful for spots without a street address (a trailhead, a parking
lot, a village square).

- `frontend/app.js`: `searchGeoAdmin(query)` calls the geo.admin.ch SearchServer directly from the
  browser (no backend proxy needed, same pattern as the existing Nominatim reverse-geocode call), debounced
  (150ms since the change below, 3-char minimum). Fails soft — an empty result list on network error, so "Pick on map" is always
  a working fallback. `setupAutocomplete(role)` wires a dropdown (mouse + arrow-key/Enter selection) under
  each of the four place-name inputs; selecting a suggestion sets the point (and its map marker) exactly
  like a map click does, via the existing `setPointCoords`.
- `frontend/index.html`: each place-name input is now wrapped in `.autocomplete`, with a `<ul
  class="autocomplete-list">` for suggestions.
- `frontend/style.css`: `.autocomplete` / `.autocomplete-list` styles (absolute-positioned dropdown,
  active-item highlight).

Not yet done / left as follow-ups if this grows past prototype stage: caching repeated queries, a backend
proxy (would only be needed for rate-limiting or hiding the upstream host, not for CORS or auth — none of
which this API requires), and cross-border coverage via Option 3 if requested.

### Bug fix: place names (e.g. a bare city name) resolving to the wrong address

`origins=address` only searches the building-address register, which has no entry for a city/town as a
whole — so typing e.g. "Bern" returned obscure street addresses that happen to contain "Bern" in their
street name (such as "Berne 210, 9064 Hundwil", ~150 km from the city of Bern) instead of the city itself,
and picking the top suggestion silently sent the wrong coordinates. Fixed by searching
`origins=address,gg25` — `gg25` is the SwissNAMES3D place-name layer (cities, villages, hamlets), and
geo.admin.ch weights those matches far higher than a street-name substring hit, so the city itself now
sorts first while full street addresses still resolve correctly.

### Bug fix: localities that aren't municipalities (Oerlikon, Verbier, Wengen…)

`gg25` is in fact the municipality layer, not SwissNAMES3D: a place that isn't a municipality of its own
couldn't be found. That covers city districts (Oerlikon, Altstetten, Wollishofen in Zürich; Ouchy in
Lausanne), resort villages inside a larger municipality (Verbier → Val de Bagnes, Wengen and Mürren →
Lauterbrunnen, Lenzerheide → Vaz/Obervaz, Les Diablerets → Ormont-Dessus) and the many former
municipalities merged away. Fixed by also searching `gazetteer` (SwissNAMES3D), keeping only settlement
names (`objectclass` `TLM_SIEDLUNGSNAME`: populated places, wards, parts of wards) whose name contains
the typed words. The rest of the gazetteer is noise here (schools, buildings, peaks, motorway exits),
and it also matches on the municipality, which would list every hamlet of Zermatt for "Zermatt".
Postcodes (`zipcode`) are searched too.

Places and addresses are two parallel requests: `limit` applies to all origins together, and the
gazetteer's many hits would crowd addresses out. Up to 5 places come first, then addresses (addresses
first when the query has a house number). A settlement shows as "Oerlikon (ZH)", with its type and
municipality underneath ("Ward · Zürich"). It counts as a "place", so public transport starts or ends
at its station.

Still not found: anything outside Switzerland (Annemasse, Lörrach, Como, Konstanz: see Option 3), and
misspellings (geo.admin.ch's search doesn't correct typos).

### Bug fix: lakeside towns placed in the lake

For a municipality (`gg25`), geo.admin.ch returns the middle of the municipality's area, and lakeside
municipalities own part of the lake: "Vevey (VD)" landed in Lake Geneva, Neuchâtel and Zug in theirs.
The same search also returns the town as a settlement name, at the town itself; the suggestion now uses
those coordinates (matched by label, e.g. "Vevey (VD)"), and keeps the area's middle only when there's
no such settlement.

## Named places (hotels, shops, stations…): Photon

*Since December 2026 the named places come from the site's own index of the same OpenStreetMap
data, not from Photon's public server: see "Our own index" at the end of this section and
[docs/place-search.md](docs/place-search.md). What follows is how the choice was made.*

geo.admin.ch has addresses and place names but no businesses, so "Astra Hotel Vevey" couldn't be found.
Named places now also come from [Photon](https://photon.komoot.io), komoot's search on OpenStreetMap
data, called from the browser in parallel with geo.admin.ch.

- **Why not Google Places:** best data, but Google's terms don't allow showing Places results on a
  non-Google map, so it would mean replacing the Leaflet/OpenStreetMap map; plus a billing account and an
  API key in the page.
- **Photon:** free, no key, open CORS, made for search-as-you-type, OSM's POIs (hotels, shops,
  restaurants, stations, venues, hospitals…) in de/fr/it/en, and near-border places too. Verified
  2026-11-01: "astra hotel vevey" → "Astra Hotel, Place de la Gare 4, 1800 Vevey" first.
- **Limits:** the public instance (photon.komoot.io) is for fair use, with no guarantee. If the app
  outgrows it: self-host Photon (open source, one Swiss/European OSM extract), or Geoapify's autocomplete
  (same OSM data, paid above a free tier). Coverage is as good as OpenStreetMap: very good in
  Switzerland, but a small business may be missing.
- **What's kept:** results within Switzerland and a strip of its neighbours (bbox), biased towards where
  the map is looking; anything with a name except what geo.admin.ch already covers (streets, addresses,
  towns) and things that are no place to meet (bus platforms, forests, fire alarms…). Up to 4, shown
  after geo.admin.ch's places and before its addresses, as "Astra Hotel, Vevey" with the address under
  it. They count as an address: public transport starts/ends at the nearest stop.
- Queries go to komoot in Germany; the privacy notice lists it.

### Words that find nothing, and the wait before a search

A shop that neither source knows ("pneus direct sevaz": geo.admin.ch has no businesses, and
OpenStreetMap only those someone has added) left the list with "Pick on map" alone, which looked like
a broken search. The list now starts with a line saying that nothing was found. If part of the words
names a town, a postcode or a settlement, those are offered under it ("Sévaz (FR)"):
`searchTownAmong` in `app.js` searches the words without the first ones and without the last ones,
the longest part first, in geo.admin.ch's places only, and keeps the names that contain the words
(geo.admin.ch also answers with names that only resemble them). This costs up to six more requests,
only for words that found nothing.

A search started 300 ms after the last key, while the servers answer in about 0.1 s: most of the wait
was ours, and nothing showed while someone typed. It now starts after 150 ms (`SEARCH_DELAY_MS`).
Measured in a headless browser, the list shows about 0.25 s after the last key instead of 0.4 s. The
first search of a visit takes about 0.1 s more, for the connections to the two servers; a
`<link rel="preconnect">` added when a field gets the focus did not change that in the same test.

Still not found: a business missing from OpenStreetMap, by its name. Only a commercial directory
(Option 1 or 3) would find those.

### A source that is slow or down

The list waited for both sources before showing anything. On 2026-11-30 Photon took 5 to 11 seconds
to answer (geo.admin.ch: 0.1 s), and for that long the list showed "Pick on map" alone: the search
looked gone. The two are other people's servers, with no guarantee, so the list no longer depends on
either (`setupAutocomplete` in `app.js`):

- It waits up to 0.4 s (`LIST_WAIT_MS`) for both, so that it usually shows once, complete, in the
  usual order. After that it shows what one of them found, with a line "Still searching…".
- The other one's places are added when they come, at the rank they would have had in time (below).
  Under a line that is highlighted with the keyboard or pointed at, nothing moves: there they go
  under what is shown.
- A request that hasn't answered after 8 s (`PLACE_SEARCH_LIMIT_MS`) is given up on, like one that
  fails: the source found nothing. "Nothing found for these words" shows only once both have
  answered or been given up on.

`backend/tests/browser/test_browser_place_search.py` plays each case (one source late, down, never
answering, both down) in a browser. What no test here can see is the services themselves: named
places are missing from the list for as long as Photon is down, and the remedy for that is the one
under "Limits" above (self-hosting Photon, or a paid service).

A click on the map had no limit of its own. On 2026-12-08 Photon took 13 to 45 seconds, and the
card on the map said "Loading…" for as long. Each of the click's two lookups (Photon for the place,
Nominatim for the town) is now given up on after 3 s (`PICK_LOOKUP_LIMIT_MS`): the card proposes
the town in place of the place, or the point's coordinates
(`backend/tests/browser/test_browser_map_pick.py`).

### Our own index (December 2026)

From 8 December 2026 Photon's public server answered in 13 to 45 seconds for hours on most days,
and its usage policy now reserves it for occasional searches. Both of the pages' questions (the
named places typed in a field, what is at a point clicked on the map) now go to the site itself:
`GET /api/places` and `GET /api/places/at`, answered from a small index of OpenStreetMap's places
that the app reads ([docs/place-search.md](docs/place-search.md)). They answer in a few
milliseconds, in the shape of Photon's answers, so the list and the card are built as before. The
time limits above stay: the site's own server can be slow or unreachable too.

Given up against Photon: typing mistakes aren't tolerated, the ranking is simpler, and a place is
shown under its own name only. For proper production use the path is Photon itself on a larger
server, recorded in [issue #125](https://github.com/jpweng/ride-sharing/issues/125).

### The best matches first

The list had no ranking of its own: towns, then named places, then addresses, each in its source's
order. Each source answers with what resembles the words, and geo.admin.ch's addresses are content
with one of them: for "kunsthaus zurich" it gives every Rue de Zurich of Bienne and Genève, and the
Kunsthaus came after them (or, from a late Photon, at the very bottom).

A line now has a score for the typed words (`matchScore` in `app.js`), counted in its name and in the
line under it, without accents or punctuation: **2 for each typed word that starts one of its words,
1 for a word that is only inside one**. "Kunsthaus, Zurich" has both words, "Rue de Zurich 3 1201
Genève" one; "epfl" starts a word of "EPFL, Ecublens VD" and is only inside "Diepflingen (BL)".

- The lines with the higher score come first (`bestFirst`), whichever source they are from. Lines
  with the same score keep the order they had: towns, named places, addresses (addresses first for
  someone typing a house number), each in its source's order. A search of one word that every line
  starts with shows as before.
- The same score decides which lines of a kind are kept (4 towns, 4 named places, the addresses that
  fill the list), before the kinds are put together.
- Tried on 2026-11-30 against the two services: "kunsthaus zurich", "bern bahnhof", "astra hotel
  vevey", "chuv", "flughafen zürich", "gare cornavin" and "epfl" start with the place meant;
  "zurich", "bern", "oerlikon", "st.gallen", "8050" and "rue de bourg 1 lausanne" show as before.

Not done: a typed word that isn't in a line at all doesn't remove the line (geo.admin.ch's streets for
one of two words stay, lower down), and nothing knows which place is the better known of two with the
same score.
