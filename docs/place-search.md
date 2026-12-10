# Place search: our own index of named places

The address fields find hotels, shops, stations and venues by their name, and a click on the map
says what is there. Both asked Photon's public server (photon.komoot.io), komoot's search on
OpenStreetMap data, until December 2026: from 8 December it answered in 13 to 45 seconds for hours
on most days, and its usage policy now reserves it for occasional searches: anything else should
run its own Photon.

The pages now ask the site itself: [backend/places.py](../backend/places.py) is a small index of
the same places, made from the same data, read by the app and asked over two routes of the API,
below. This describes the index, how it is built, how it reaches the server, what the pages ask of
it, and why it is this and not Photon.

## The choice: simple and low-cost now, Photon for production

Running Photon ourselves was measured ([#123](https://github.com/jpweng/ride-sharing/pull/123)): it
answers in 10 to 30 ms, tolerates typing mistakes and ranks well, but it needs 512 MB of memory at
least and about 768 MB to answer well under load. The server's 2 GiB are taken by the app, the proxy
and the routing server, so Photon means a larger server (`t4g.medium`), at about twice the price.

At the current stage the site favours a simple, low-cost setup over a mature and more expensive
one. So:

- **Now:** this index. One SQLite file of about 250 MB (Switzerland and Liechtenstein whole, and
  the strip of their neighbours the pages search), read by the app in a few milliseconds with a few
  MB of memory, on the server the site has.
- **For proper production use:** Photon itself, on a `t4g.medium` server. What was measured and
  built for it is kept in [issue #125](https://github.com/jpweng/ride-sharing/issues/125): the
  image's build and measurement scripts (#123) and the Terraform change (#124, never applied).
  Because the index answers in the shape of Photon's API, the pages won't change for it: only the
  address they ask (`PLACES_URL` and `PLACES_AT_URL` in `frontend/app.js`) and its parameters.

What the index gives up against Photon:

- **No tolerance for typing mistakes.** "kunsthuas" finds nothing. Accents and capitals don't
  matter ("zurich" finds Zürich).
- **A simpler ranking**: three kinds of match and an importance, below. Photon weighs many more
  signals.
- **Names in their own language.** Photon can answer "Geneva Airport" to an English page; the index
  finds the place by that name and shows "Genève Aéroport".
- **Data as old as the last build**, like Photon's own weekly files.

## What is in it

The index is built from the files GraphHopper publishes every week for Photon
([download1.graphhopper.com](https://download1.graphhopper.com/public/)): OpenStreetMap's places
(© OpenStreetMap contributors, ODbL), a country a file, one JSON object a line. It keeps what is
inside the box the pages search (`places.BBOX`: Switzerland and Liechtenstein whole, and a strip of
Germany, France, Italy and Austria), in three tables:

| Table | What | From the data |
|---|---|---|
| `place` | a named place: where it is, its name, address and kind | every named object, except the kinds below |
| `place_words` | the words a place is found by (SQLite FTS5) | its names and kind, its town, the rest of its address |
| `address` | a house number of a street, by cell of the map | every object with a street and a house number and no name to show |

Left out, as the pages did with Photon's answers: towns, streets, forests, rivers and the like
(`SKIPPED_KEYS`; towns and addresses in the fields come from geo.admin.ch), and now also hiking
signposts and the railway's yards, switches and platforms. A bus stop or a stop of a track is in
`place` for the map, but a search doesn't find it.

## What a search finds

`places.search("hotel bern", lat, lon)`. Each typed word must start a word of the place: "kunsth
zur" is the Kunsthaus in Zürich. Small words ("de", "la", "zur") are left out, except the last one,
which may be a word being typed. Three kinds of match, the best first:

1. **Every word is in the place's names or its kind.** The names include the other names
   OpenStreetMap knows ("Zürich HB" for Zürich Hauptbahnhof) and the ones in German, French,
   Italian, English and Romansh. The kind is a few words per sort of place, in the site's languages
   (`TYPE_WORDS`): a station is also found by "bahnhof", "gare", "stazione", so "bahnhof bern" is
   the station named Bern.
2. **Every word is in its names, its kind or its town**: "hotel bern" gives the Hotel Bern first
   (kind 1), then the other hotels of Bern.
3. **Every word is somewhere**: its street, village, quarter or postcode too. Not its canton or
   district: "bern" would find every place of the canton.

A weaker kind of match is only asked for while the better ones haven't filled the list (12 places).

Within a kind of match, the important places come first: OpenStreetMap's importance as the data
gives it (0.3 to 0.6 for places everybody knows, almost nothing for a kiosk), plus a bonus for
stations and airports (`TYPE_BONUS`), plus up to 0.1 for being near the point the map is looking at
(`NEAR_BONUS`, halved 5 km away): enough to order two shops of a chain, never enough to put a kiosk
before the main station. Several objects of the same name in the same town (a station, its
building, its stops) are one line.

The data gives some main stations no importance at all (Lausanne, Schaffhausen and Biel/Bienne in
December 2026), and "lausanne" then found Lausanne-Flon first. A station that bears its town's name
and has no importance gets 0.55 of its town's (`MAIN_STATION_SHARE`): what such stations have where
the data says both.

The places are numbered from the most important down, and a search reads its matches in that
order, 200 at most (`CANDIDATES`), plus 100 around the map's point when there were more. So a word
that matches thousands of places ("restaurant") costs no more than a rare one.

## What is at a point

`places.at(lat, lon, radius_m)`: the named places (stops included) and the addresses within the
radius, nearest first, 9 places and 3 addresses at most. It reads the cells of the map the circle
touches (`CELL`, half a thousandth of a degree).

Both answers are Photon's GeoJSON (`{"features": [{"geometry": {"coordinates": [lon, lat]},
"properties": {"name", "city", "street", "housenumber", "postcode", "countrycode", "country",
"osm_key", "osm_value"}}]}`), so the pages' code reads them as it read Photon's.

## The API

Two routes ([backend/routes/places.py](../backend/routes/places.py)), public like the search of
drives: the address fields are there before anybody signs in. They only read the index.

| Route | Parameters | Answers |
|---|---|---|
| `GET /api/places` | `q` (what is typed, 200 characters at most), optional `lat` and `lon` (where the map is looking), `limit` (1 to 20, 12 without), `lang` (two letters, for the country's name) | the places found, the best match first |
| `GET /api/places/at` | `lat`, `lon`, optional `radius` in metres (up to 1000, 100 without), `lang` | the places and addresses within the radius, nearest first |

Errors: 422 for a parameter that is missing or out of its range; 503 `places_unavailable` where
there is no index to read (a developer's machine, a server before its first one arrived, a file
that isn't one). The pages then show no named places, as when Photon's server didn't answer.

What the pages ask (`frontend/app.js`):

- **An address field** (`searchNamedPlaces`): `GET /api/places` with the words typed, the middle of
  the map and the page's language, next to geo.admin.ch's search of towns and addresses; the two
  lists are merged ([address auto complete.md](../address%20auto%20complete.md)). An answer that
  takes more than 8 s (`PLACE_SEARCH_LIMIT_MS`) counts as none.
- **A click on the map** (`placesAt`): `GET /api/places/at` with the point and a radius that grows
  as the map is zoomed out (40 to 300 m). An answer that takes more than 3 s
  (`PICK_LOOKUP_LIMIT_MS`) counts as none: the card proposes the town
  ([Passenger page](passenger-page.md)).

What a visitor types for a named place, and the points they click, so reach no other service than
the site (the privacy notice says so, `frontend/privacy.html`); geo.admin.ch still gets the typed
words for towns and addresses, and Nominatim the point for the town's name when the map is zoomed
out. Like any request, they are in the server's logs for 14 days.

The [outside-services checks](outside-services.md) ask the index "bahnhof bern" every five minutes
(`places`): a server without an index, or with a file it can't read, is told by an alarm.

## How the index reaches the server

The index is data, not code: it isn't in the app's image. It is published as files of this
repository's `places-index` release, and each server fetches it at its deploys.

1. On `main`, the *Places index* workflow builds the index, packs it
   ([places/pack-index.sh](../places/pack-index.sh)), has the app's image fetch and read what it
   packed, and uploads two files to the release:
   `places-v1.db.zst`, the index compressed, and `places-v1.json`, which describes it (its SHA-256
   and size, its size unpacked, the places it holds, the date of their data). The number is the
   index's layout (`places.SCHEMA_VERSION`): code that reads another layout asks for other files.
   Then it starts a deploy. It runs when the index's code changes, on the 3rd of each month for
   fresh data, and by hand.
2. At each deploy, before the app starts, [deploy/deploy.sh](../deploy/deploy.sh) runs
   [backend/places_fetch.py](../backend/places_fetch.py) in the app's image, as the app's user. It
   reads the small file, and downloads the index only when it is another one than the server has:
   to a file next to it on the data volume, checked against what was announced (SHA-256, sizes, the
   number of places), then put in its place in one move.
3. The app reads `/data/places.db` (`PLACES_DB` in [deploy/compose.yaml](../deploy/compose.yaml)).
   It notices a file that was replaced and reads the new one, without a restart.

A deploy never fails because of the index. When nothing is published yet, GitHub doesn't answer,
the file isn't the one announced, or the disk has less than 1 GB left beside the new index (the
site's database is on the same volume), the deploy's log says why, the index stays as it was, and
the site goes on with it, or without named places if it had none.

On a developer's machine: `python backend/places_fetch.py places.db` fetches the published index,
and `PLACES_DB=places.db` makes the app read it.

## Building and measuring it

- [places/build-index.sh](../places/build-index.sh) downloads the five countries' files one after
  the other (checking each MD5), and pipes their lines to `python backend/places.py build
  <index>`. A line outside the box is told by its coordinates without being read, which is most of a
  neighbouring country's file. It needs no more than about 100 MB of memory.
- [places/measure-index.py](../places/measure-index.py) times the pages' questions against an index
  (a search per letter typed, lookups of points in town centres) and lists what a few searches
  find, across the border too.
- [.github/workflows/places-index.yml](../.github/workflows/places-index.yml) runs both, and packs
  the index: on pull requests that change any of this, where nothing is published, and on `main`,
  where the index is then published and deployed (above). The tables are in the run's summary.

The run of 10 December 2026, on GitHub's arm64 runner:

| | |
|---|---|
| Data read | 4.9 GB compressed, five files |
| Places | 517,898, of which 447,449 a search finds |
| Addresses | 3,297,637 |
| Index | 248 MB (76 MB compressed with `zstd -19`) |
| Build | 25 minutes, downloads included; 78 MB of memory at most |
| A search, a letter at a time (224 asked) | 2.0 ms on average, 5.6 ms for 95%, 11.9 ms at most |
| What is at a point (54 asked) | 2.9 ms on average, 8.5 ms for 95%, 10.7 ms at most |

Across the border it finds what it should: "konstanz bahnhof", "gare d'annemasse", "como san
giovanni", "bregenz bahnhof", "lörrach" and "saint-louis gare" each give that town's station first.

By hand, from a data file already downloaded:

```bash
zstd -dc photon-dump-switzerland-liechtenstein-1.0-latest.jsonl.zst | python backend/places.py build places.db
python backend/places.py search places.db kunsthaus zur
python backend/places.py at places.db 46.9480 7.4474 100
```

`backend/tests/test_places.py` covers what goes into the index and what the two questions answer,
on a handful of made-up lines; `test_places_api.py` the two routes; `test_places_fetch.py` the
download: what is fetched, and every way it gives up and leaves the index as it was.
