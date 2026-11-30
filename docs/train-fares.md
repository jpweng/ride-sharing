# Train fares

[backend/fares.py](../backend/fares.py) gives the 2nd class full and half fare for a trip:

- **Always:** the national distance tariff, T601 (Alliance SwissPass, edition of 1 June 2026),
  whose price table it reproduces exactly (tested km by km up to 1000 km). The result is labelled
  `approximate: true` because the tariff distance is estimated (below). Fare networks' zone
  tickets, route prices and saver tickets differ. When the T601 changes (usually each December),
  update `T601_RATES_RP_PER_KM` and `T601_EDITION`.
- **With `OJP_API_KEY` set** (a key from [opentransportdata.swiss](https://opentransportdata.swiss)):
  a public transport connection gets the price the ticket shops' own system gives for it, on
  mountain lines too. Switched off until the key is there: see
  [Switching on the real prices](#switching-on-the-real-prices).

Ride prices are capped with the distance tariff of the distance ridden, so every listed drive and
match is priced without a network call.

## The distance the tariff is applied to

- **A ride:** the road distance of the part ridden (`fare_for_road_km`). Rail and road distances
  between Swiss towns are usually close.
- **A public transport connection** (`fare_for_connection`: the public transport option of a
  search, and the public transport part of a [combined trip](combined-trips.md)): the way the
  connection goes. Each of its legs says how far it goes along the stops it calls at (`path_km`,
  from the timetable's answer) and in a straight line between its ends (`straight_km`); its
  tariff km are the first × 1.05, or the second × 1.25 when that is more (a train that calls
  nowhere in between has only its two ends). The connection priced is the one to take, the
  first of the option.
- **Two stations without a connection's legs at hand** (`fare_between_stations`): the straight
  line between them × 1.25.

The straight line between the two ends of a connection was what the tariff was applied to until
issue #94: Scuol-Tarasp → Müstair is 22 km in a straight line and 56 km by train to Zernez and by
bus over the Ofenpass.

## No price where the distance says nothing

A connection gets **no price** (`fare: null`) when one of its legs isn't priced by its distance
(`priced_by_distance`):

- a **mountain or tourist railway** (`OWN_PRICE_OPERATORS`: Rhätische Bahn, Matterhorn Gotthard
  Bahn, Zentralbahn, the Jungfrau region's railways...): their tariff km are surcharged, up to
  three times the line's length (Visp → Zermatt: 33 km, sold at the price of 112);
- a **cableway, a funicular, a boat, a tourist train or an express bus**
  (`OWN_PRICE_CATEGORIES`, the timetable's category of the leg);
- a **bus leg of 20 km or more** (`LONG_BUS_KM`): a regional line, in the mountains more often
  than not, with surcharged tariff km.

There the tariff's table gives a third to a half of what the ticket costs, which is worse than no
figure. The page then says "Ticket, 2nd class: price on SBB's site" where the price would be, and
each connection keeps its "Tickets on SBB" link. A combined trip with such a leg shows the ride's
price "+ ticket", and "the train ticket isn't included". A line missing from the list keeps its low estimate; a
line there by mistake only loses it. With `OJP_API_KEY` set, the service's price is given on these
lines too.

## The real prices

With a key, the price of a connection comes from opentransportdata.swiss: an OJP 2.0 trip request
between the connection's two stations, then an OJPFare request for the trips it answers, 2nd
class, an adult without a travelcard. OJPFare is backed by NOVA, the system Swiss tickets are
sold from. First tried with keys on 30 November 2026: Lausanne → Genève CHF 23.80, Zürich HB →
Bern CHF 53.00, Visp → Zermatt CHF 38.00, Scuol-Tarasp → Müstair CHF 37.60 (issue #94's price on
SBB).

- **Which ticket:** the ordinary one ("Streckenbillett", product 125), else the cheapest single
  ticket of a fare network. Saver tickets and day passes are passed over: the service adds a
  discounted day pass to long trips (product 2361), which its documentation says to filter.
- **Several departures at once.** The service gives one ticket per class for a trip, the
  cheapest: a saver ticket wherever one is on sale, which is most trains outside the rush hours
  (Lausanne → Genève at 10:00: CHF 14.80). The ordinary ticket costs the same on every train, so
  the price is asked for 8 departures from 06:00 on the next working day (`OJP_TRIPS_ASKED`,
  `price_check_time`), in one request: some of them have no saver ticket, and theirs is the
  price. Not the time of the search, then, which changes nothing to an ordinary ticket. Saver
  tickets on all of them: no price from the service, and the distance tariff, or
  [the trip's parts](#a-connection-priced-in-parts) where the tariff says nothing.
- **An adult at the full fare** is a traveller with an empty list of travelcards in the request.
  Without a traveller the service prices for a half-fare card; with a traveller that has no such
  list it fails. A trip it has no price for is answered with HTTP 400, which is no price and not
  a failure.
- **Still "about":** `source` is `ojp` and `approximate` stays `true`. The service is a beta that
  answers from a test system, and says its prices aren't binding.
- **A search never waits for it.** A price that isn't known yet is asked for in the background.
  The public transport option takes it if it is there within 2 seconds (`OJP_WAIT_S`; the
  service takes about 1.5); a
  combined trip's leg doesn't wait at all. Otherwise the search marks the price as pending, and
  the page loads it by itself: [A price that is still loading](#a-price-that-is-still-loading).
  A price is kept for a day per pair of stations, a failure for ten minutes.
- **The requests are counted.** The service is free of charge below 50 requests a minute and
  20,000 a day for a key, and billed above. A price is two requests. No more than 30 a minute and
  10,000 a day go out (`OJP_MAX_PER_MINUTE`, `OJP_MAX_PER_DAY`); past that, no price is asked for
  until the minute or the day is over. The count is the server's own, started again when it
  restarts.
- **After 5 failures in a row** the service is left alone for a quarter of an hour
  (`OJP_PAUSE_AFTER_FAILURES`, `OJP_PAUSE_S`). Any error, timeout or unexpected answer gives the
  distance tariff.
- **What is sent:** the two stations (their numbers and names) and the time of the connection.
  Nothing about who is searching. The privacy notice names the service.

### A connection priced in parts

Einsiedeln → Verbier by the gondola had no price on 1 December 2026: the service answered with four
departures and a saver ticket for each (CHF 87.20 to 95.40, and a saver day pass), so no ordinary
ticket; and the distance tariff says nothing about a connection with a cableway. The card of a
ride combined with it showed the ride's CHF 3.50 next to another card's CHF 125.20. The same day
the service priced Einsiedeln → Le Châble (CHF 116.80) and the gondola alone (CHF 6.40).

So a connection with a leg that isn't priced by its distance, for which the service has answered
without an ordinary ticket, is priced as **the sum of its parts' tickets** (`fare_in_parts`):

- The parts are the runs of legs priced the same way: the trains to the valley station, then the
  cableway. Each is asked for from where the one before ended (a leg's `to_station`, the last
  stop the timetable gives for it) to where it ends; the first from the connection's start, the
  last to its end.
- A part's price is the service's. Without it, a part priced by its distance takes the distance
  tariff; any other part has no price, and neither has the connection, as before.
- `source` is `parts`, and the price is "about", like every price here: the tickets of two parts
  cost at least what one ticket for the whole trip does.
- The parts are asked for once the service has answered for the whole trip, in the background
  like every price: two more lookups (four requests) for such a connection, kept for a day.
  Until they are known the price is pending (below): the page shows that it is loading, never a
  sum of what happens to be known. When the service fails, nothing more is asked.

### A price that is still loading

A price the service hadn't given yet used to arrive for the next search only. With a Search
button, people search once: they saw the distance tariff, or "+ ticket", and never the price. And
a trip priced in parts showed "CHF 3.50", then "≈ CHF 102", then "≈ CHF 123" over three searches.

So a search says when a price is **pending**, and the page loads it:

- **`fare_pending`**, next to every `fare` a search gives (`fares.priced`: the public transport
  option, each public transport leg of a combined trip): `null`, or a key while the service is
  still being asked, for the whole trip or for one of its parts. `fare` is then what there is
  without the answer (the distance tariff, or `null`), for a page that doesn't know the key. A
  combined trip also has `transit_alone_pending`, the option's key, while the price it compares
  its total with is pending. Not pending: a price from the service, its answer without one, a
  failure, no API key, or too many requests for now.
- **`GET /api/fares/{key}`** ([backend/routes/fares.py](../backend/routes/fares.py)), public like
  the search: `{"known": true, "fare": ..., "pending": ...}`. The server waits for the service up
  to 6 seconds (`FARE_ANSWER_WAIT_S`), the whole trip and then its parts within the same wait;
  `pending: true` says it still hasn't answered. A key the server doesn't know answers
  `{"known": false, "fare": null, "pending": false}`: keys are kept a quarter of an hour, in
  memory, and a restart forgets them. A key that isn't one (20 hexadecimal characters) is a 422.
  Only a search gives keys, so nothing is asked of the price service here that a search didn't
  already ask: no new way to use up its allowance.
- **The page** ([frontend/fares.js](../frontend/fares.js)) shows a small wheel and "Loading the
  price…" where the price will be: on a combined trip's first line in place of the total, on its
  leg's line in the details, and on the public transport option's. When a part of a search
  arrives it asks for each pending key once (two trips often share a leg), at most twice
  (`FARE_TRIES`), and puts the price in place: the card stays as it is, open or not. After that,
  or when the server doesn't know the key or can't be reached, the card shows what there is: the
  price the search gave, or "+ ticket". A price that arrives after another search isn't shown.

### Switching on the real prices

1. Register on <https://api-manager.opentransportdata.swiss/> and create an app there for each of
   the two API products, "OJP 2.0" and "OJP Fare": each gives a key (a token) of its own. The
   first is `OJP_API_KEY`, the second `OJP_FARE_API_KEY`.
2. Try it, from a checkout of the repository, with the key typed in the terminal:

   ```bash
   OJP_API_KEY=<the first> OJP_FARE_API_KEY=<the second> uv run python backend/admin.py check-fares
   ```

   It asks for four trips (eight requests) and prints each one's price next to the distance
   tariff, with the tickets the answer held. "4 of 4 trips priced." means the site can use it. A
   refusal (HTTP 403) from an address ending in `/ojpfare/`: the second key is missing or isn't
   the price service's.
3. Set them for the site, then deploy (run "Test and deploy" again, or merge anything):

   ```bash
   gh secret set OJP_API_KEY        # asks for the value
   gh secret set OJP_FARE_API_KEY
   ```

4. Search Scuol-Tarasp → Müstair on the site: "Public transport" shows "about CHF 37.60 (half fare
   about CHF 18.80)" where it said "price on SBB's site" (if not at once, on a second search a few
   seconds later). On the server,
   `docker compose exec app python backend/admin.py check-fares` asks the same four trips with
   the site's own key.

To switch it off again: `gh secret delete OJP_API_KEY`, and deploy. The secrets are GitHub's
(encrypted, readable by the deployment only), which writes them into the server's `.env` file
like the other settings ([Deploying to AWS](deploying-to-aws.md)).

`OJP_TRIP_URL` and `OJP_FARE_URL` override the two addresses (not passed in production).
