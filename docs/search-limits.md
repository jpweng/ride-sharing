# Search limits

A passenger gives a start, a destination and a time: when they want to leave, or when they want to
be there. How far a drive may pass from them, and what
is proposed for the rest of the way, is decided by the app:
[backend/search.py](../backend/search.py) and [backend/transit_legs.py](../backend/transit_legs.py).

## How far a search looks

- **Usually 10 km** (`SEARCH_RADIUS_KM`): the drives whose route passes within 10 km of the start
  and of the destination, with a pickup within 4 hours of the time asked for.
- **30 km when nothing bookable is that near** (`WIDER_RADIUS_KM`): if none of those drives can
  be booked (there are none, or only demo drives), the bookable drives passing within 30 km of
  both ends are added, marked `wider: true`. Demo drives are left out of this wider look.
- **Never further than the trip is worth:** as in every search, the way to the pickup and the
  way from the drop-off together must be shorter than the trip itself (`matching.match_drive`),
  so a 30 km detour is only proposed for a long trip.
- **Near by road too:** those 10 km (or 30) are a straight line, which says little across a
  mountain or a lake. A drive is left out when the road between its route and the passenger's
  start, or their destination, is more than twice as long: 20 km for the 10 km, 60 km for the 30
  ([below](#near-by-road-too)).

## Near by road too

A Sion → Lausanne drive passes 8 km from Verbier, as the crow flies: on the motorway near Saxon,
39 km of road below it. Dropping a passenger there is no way to Verbier, so the drive is left out
of a search for it, as a drive for the whole trip and as a
[ride with public transport](combined-trips.md) ([backend/road_gaps.py](../backend/road_gaps.py)).

- **Twice the straight line's limit** (`ROAD_FACTOR`): the road from the car's route to the
  passenger's place is at most 20 km where the search looks 10 km around, 60 km where it looks 30.
  In flat country 10 km as the crow flies are 13 to 15 km of road, so nothing changes there.
- **Measured from where a car can leave its route.** The closest point of a motorway is seldom
  that: 5 km from Burgdorf, the closest point of the A1 is 27 km of road from it, by the next exit,
  and 2 km before, 7 km. The shortest road from the closest point and from the points 2, 4, 6, 8
  and 10 km before it on the route counts (`BACK_KM`). The pickup and the drop-off the search
  gives stay where the route is closest.
- **Within 1 km nothing is asked** (`NEAR_KM`): the car is there.
- **Asked of our routing server**, one OSRM `table` call for 16 places ([Routing](routing.md)),
  outside the search's own turn: demo drives on the same trip pass at the same place, asked about
  once, and a search asks only as far down its list as its 20 drives need, 6 calls at most. The
  drives past those are left out.
- **What isn't known stays.** Without the routing server, or for a place it knows no road to, the
  straight line is all there is to go by: no drive is left out for it, and a search never fails.
- **A search only.** A ride request keeps the straight line (`search.upcoming_matches`), and so
  does a booking (`bookings.MAX_GAP_KM`).
- **The same measure on a drive's card:** how far by car its drop-off is from the destination
  (`dropoff.onward`, [below](#names-and-the-way-on-for-each-match)).

## Leave at, or arrive by

The time is one of two things (`time_kind`, `matching.match_drive`):

- **`depart`** (the default): when the passenger wants to leave. The pickup is compared with it,
  up to 4 hours either way.
- **`arrive`**: when they want to be there. The drop-off is compared with it: never after it
  (times show to the minute), and up to 4 hours before; the latest arrival in time comes first. It
  is the car's drop-off that is in time, which decides whether a drive is found. The passenger is
  at their destination a walk later: their card counts it, says so when that is after the time
  they asked for, and comes after the others then (below). The public transport
  alternative is asked for connections that arrive by that time too, and starts with the one to
  take: the one that leaves last (`transit.best_first_to_arrive_by`). One that leaves before the
  quickest and takes over an hour longer is left out: for a village with a few buses a day, the
  timetable also answers with leaving the evening before.

**A card says when its trip doesn't keep that time** (`frontend/asked_time.js`), right under its
times, in a warning's colours: "Leaves 25 min before the time you asked for (08:00)" on a trip
that starts before a time to leave at, "Arrives 20 min after the time you asked for (18:00)" on
one that ends after a time to arrive by. The search shows such trips on purpose (a pickup up to 4
hours before, and for a [ride with public transport](combined-trips.md) the walk to or from the
car), and the note is what keeps a passenger from taking the card's first time for the one they
gave. It compares the two times on the card's first line with the search's own time, from 5
minutes' difference (less is "on time", as in the details). The other way round, leaving later or
arriving earlier, is what they asked for and says nothing. The trips with the note are the ones
a search gives after the others.

The results stay one list, at most 20: the best ones (closest in time and place,
`matching.merit`). They are given **in the order of their time, as a timetable gives its
connections** (`search.kept_time_first`), by the passenger's own times (when they leave for the
pickup, not when the car is there):

- **"Leave at 08:00":** first the drives that keep the time, the earliest first (08:05, 08:40,
  09:20), then those that leave before it, the closest to it first (07:55, 07:35).
- **"Arrive by 09:00":** first those that are there by then, the latest arrival first (the one to
  take), then those that arrive after it, the closest to it first.

"Keeps the time" is what a card says nothing about (below): less than 5 minutes off
(`ON_TIME_MIN`, the page's `MINUTE_STEP`). Which drives are in the list doesn't depend on the
order: how close a drive passes decides whether it is one of the 20, not where it is among them.
Above them,
the page says when it looked further, and those drives carry a "further away" label. A drive
found this way can be booked like any other: a [booking](booking.md) accepts the same 30 km
(`bookings.MAX_GAP_KM`).

Ride requests keep 10 km: a request tells drivers about a trip, and a driver 30 km away is told
only if they chose that with an [area](driver-areas.md).

## Public transport to the pickup and from the drop-off

A drive rarely passes at the door. For each match, the app may propose a public transport
connection from the passenger's start to the pickup (`first_mile_transit`) and from the drop-off
to their destination (`last_mile_transit`), each `{from_station, to_station, connections}`.

A leg is proposed only when it makes sense:

- **The gap is at least 3 km** (`MIN_GAP_KM`). Nobody takes a bus for 1 or 2 km.
- **There is a stop within 3 km of where the drive passes** (`MAX_STOP_KM`), and it isn't the
  stop the passenger would start from, or end at, anyway.
- **A connection fits the car's time.** To the pickup: it arrives at least 10 minutes before the
  car (`TRANSFER_MIN`); the two that leave the least waiting are shown. From the drop-off: it
  leaves at least 10 minutes after the car arrives.
- **The leg takes at most 2 hours, waiting included** (`MAX_LEG_MIN`): a first bus the next
  morning is not a way home.

Otherwise the match shows nothing for that end. The stations are chosen as for the public
transport option: a town picked by name means its station, an address or a point on the map the
nearest stop (`transit.resolve_station`).

Connections come from transport.opendata.ch, a free, rate-limited service: only the first 5
matches that need a leg get one (`MAX_MATCHES`), those that can be booked first, and answers are
cached for a few minutes ([backend/transit.py](../backend/transit.py)). If the service can't be
reached, matches simply come without legs.

## Names and the way on, for each match

So a card can be read without the map, each match's `pickup` and `dropoff` carry more
([backend/meeting_points.py](../backend/meeting_points.py)); the page words it:

- **`name`** (both points): the nearest public transport stop when it is at most 500 m away, else
  `null`. It comes from the timetable service already used for legs (`transit.nearest_named_station`:
  same service, same cache, no new party receives coordinates, so the privacy page is unchanged).
  OSRM's `nearest` isn't used: our server runs without the data street names need
  (`--disable-feature-dataset ROUTE_STEPS`), and a street name lacks its town. The stop is near the
  point, not at it, so the card says "near". Lookups are limited per search: 12 different uncached
  points, those of the rides that can be booked first, asked four at a time (for the whole app)
  and given 3 s in all; when the service doesn't answer within that, it isn't asked again for a
  minute. A point that got no name isn't asked again for 2 minutes. No name never fails a search:
  the card falls back to the wording without a place.
- **`pickup.walk_min`**: the way from the passenger's start on foot, `null` when the pickup is
  200 m or less away.
- **`dropoff.onward`**: the rest of the way to the destination, `{walk_min, car_min, transit_min,
  walk_km, car_km, source}`, or `null` when the drop-off is 200 m or less from it (`NEAR_KM`).
  - `car_min`, `car_km`: OSRM's `table` for the matches' drop-offs, 16 different ones a call
    (same timeouts and circuit breaker as routes), `source: "osrm"`; without OSRM an estimate from
    the straight line (`"estimate"`). The road counts **from where the car can leave its route**,
    as for a drive [near by road](#near-by-road-too): the shortest from the drop-off and from 2
    to 10 km before it, never from before the pickup. For Burgdorf, a Bern → Zürich drive says
    7 km by car, from the exit before, not 27 km round by the next one.
  - `walk_min`: **an estimate, not a walking route**: a distance at the walking pace used for
    ranking (12 min per km, `matching.MINUTES_PER_GAP_KM`). The distance is OSRM's road distance
    when there is one, else the straight line times 1.3; never below the straight line. The same
    estimate gives `pickup.walk_min`. The card leaves a walk of more than an hour out, and shows
    longer times in hours and minutes.
  - `transit_min`: from the car's drop-off time to the arrival of the first connection of
    `last_mile_transit`; `null` when there is no such leg (no extra timetable call).
- **`starts`, `arrives`, `total_min`**: the passenger's own trip (`meeting_points.with_own_times`).
  It starts `pickup.walk_min` before the car's pickup and ends `dropoff.onward.walk_min` after its
  drop-off, each walk counted up to an hour (`MAX_WALK_MIN`). Beyond, it is no walk: the trip is
  counted from the car at that end, and the card says how far the car passes. The card's first
  line shows these times, its note about the time asked for and the order of a search's drives
  go by them, and its details give each walk as a step ("15:55 → 16:15, On foot to the pickup").
  A [ride with public transport](combined-trips.md#the-trips-times) counts its walk the same way.

The page also links the way from the start to the pickup and from the drop-off to the destination
to Google Maps' plain URL scheme (`https://www.google.com/maps/dir/?api=1&origin=…&destination=…`,
new tab, `rel="noopener"`): no Google API, no key, nothing sent from the server.

## In the API

`POST /api/match` (see [API](api.md)) returns, next to `driver_matches` and `transit_option`,
`search_radius_km` and `wider_radius_km`; each match has `wider`, `first_mile_transit` and
`last_mile_transit`.
