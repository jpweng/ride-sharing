# Train fares

[backend/fares.py](../backend/fares.py) gives the 2nd class full and half fare for a trip:

- **Always:** the national distance tariff, T601 (Alliance SwissPass, edition of 1 June 2026),
  whose price table it reproduces exactly (tested km by km up to 1000 km). The result is labelled
  `approximate: true` because the tariff distance is estimated (below). Fare networks' zone
  tickets, route prices and saver tickets differ. When the T601 changes (usually each December),
  update `T601_RATES_RP_PER_KM` and `T601_EDITION`.
- **With `OJP_API_KEY` set** (a key from the [opentransportdata.swiss](https://opentransportdata.swiss)
  API manager): the public-transport option of a search gets the real fare between its two
  stations, from an OJP 2.0 trip request and the (beta) OJPFare service, cached per station pair
  for a day. `OJP_FARE_API_KEY` overrides the key for the fare service, `OJP_TRIP_URL` and
  `OJP_FARE_URL` the endpoints. Any error or timeout falls back to the distance tariff. The
  deployed app doesn't pass this variable yet ([deploy/compose.yaml](../deploy/compose.yaml)).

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
price alone, "without the train ticket". A line missing from the list keeps its low estimate; a
line there by mistake only loses it. With `OJP_API_KEY` set, the real fare is given on these lines
too.
