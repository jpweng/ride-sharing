# The passenger page

"Find a ride" (`#/ride`) is one card with two fields, From and To, straight on the page, above a
centred column of results. On a wide screen (980 px and more) the card is one bar, wider than the
column: From, To, when and the Search button, in a row. There is no map on the page. Under the
title, one sentence says what the service is, for someone who sees it for the first time ("Get a
seat with a driver going your way, combined with public transport when needed."); it makes way for
the results of the first search and doesn't come back between two searches. The code is
[frontend/passenger.js](../frontend/passenger.js) and
[frontend/styles/passenger.css](../frontend/styles/passenger.css), on top of the search and the
map in [frontend/app.js](../frontend/app.js).

## The two fields

- Typing finds addresses and places, as before (`setupAutocomplete` in `app.js`).
  Words that find nothing (a shop neither search knows) get a line saying so, and under it the
  town they name, if they name one. See [address auto complete.md](../address%20auto%20complete.md).
- A field that is still empty offers the places of the passenger's recent searches (the same
  `GET /api/ride_requests` that used to fill the "recent searches" list), for From their starts
  first, for To their destinations.
- The last entry of every list is "Pick on map": it opens the map. A click there proposes what is
  at that spot in a small card (a restaurant, a shop, a stop, a park, a company..., otherwise the
  address, with the other places right next to it); "Use this place" takes it and closes the map.
  Zoomed out too far to tell places apart, a click proposes the town. The places come from
  the site's own index of OpenStreetMap's places (`placesAt` in `app.js`,
  [Place search](place-search.md)), and the driver's form
  and the driver's areas pick the same way. A lookup that hasn't answered after 3 s
  (`PICK_LOOKUP_LIMIT_MS`) is given up on: the card then proposes the town, and the point's
  coordinates if the town's lookup doesn't answer either.
- The round button swaps the two.
- A field always shows the place the search uses: left with other words than that place's name
  (emptied, half typed, the map closed without picking), it shows the name again.

Scripts add entries to a field's list through `FIELD_SUGGESTIONS` in `app.js` (role -> a function
of what is typed, returning places or things to do).

## Searching

**A search starts when the passenger asks for one:** the "Search" button, or Enter anywhere in
the form (`startSearch` in `passenger.js`). Filling the form in starts none. A search is three
requests to the server, which asks the roads and the timetable for the drives it looks at; started
by every change, a trip with its date, hour and minutes was four or five of them, and the
passenger wanted the last one only. The button is under the form, as wide as it; on a wide screen
it ends the bar, and where the bar is at its narrowest (980 to 1099 px) it is a magnifying glass,
so that the places keep their room.

- Enter on a place highlighted in a field's list chooses that place, as before; Enter again is the
  search. A key held down is one search.
- With an end of the trip missing, the page says which ("Choose where you're going.") and puts the
  cursor in its field. Words typed in a field without choosing a place count as missing: the search
  would be for the place chosen before.
- Three things start a search without the button, each one the continuation of a search the
  passenger asked for: the page that comes back with [the trip it remembers](#the-last-trip-is-remembered)
  (a reload, the tab of the emailed sign-in link), signing in while results show (the drivers'
  names come with it), and a click that asks for a request's search ("See the drives" in the inbox,
  a ride request under the form).

The search is for now, rounded up to five minutes, unless the passenger chose a time that is still
ahead. The time shows once both ends are set, to be chosen before the search (on a wide screen it
is in the bar from the start). Next to it, "Leave at" can be turned into "Arrive by" (see
[Search limits](search-limits.md)); without a time chosen, that is for arriving in an hour.
A search opened from a ride request keeps the request's time and what it stands for. Only the
latest search's answer is shown.

**The results go the moment the form changes** (`formChanged` in `passenger.js`): a place, the
date, the hour, the minutes, "Leave at" or "Arrive by", the swap. What was found is for another
trip or another day, and so are its links and buttons. A "Tickets on SBB" link left there would
open SBB for the day that was in the form before, and "Request a seat" would ask for that day's
drive. An answer of the search before that arrives after the change isn't shown either. The page
then shows the form alone, until the passenger searches.

The date's calendar offers no day that has passed, here and in the driver's form (`noPastDates` in
`app.js`): the field's earliest date is today, and a date typed before today becomes today when
the field is left. A time earlier today is still a time that has passed: the search goes back to
now, and offering a drive answers `departure_past`.

**Every time on the site is Swiss time**, whatever time zone the visitor's device is set to
(issue #112). The times the page shows (`fmtClock`, `fmtTime` in `app.js`): a drive's and a
walk's come without an offset and are shown as written; public transport's come with one
("…T17:14:00+0100") and are shown in `Europe/Zurich`, where they used to be turned into the
device's time (08:14 in Los Angeles, between a car's 16:55 and SBB's 17:14). And "now"
(`swissNow`): the time the forms propose, the search "for now", today as the earliest date, and
whether a time has passed are Switzerland's, where they were the device's.

Asking drivers for a ride ("Ask drivers for this ride") needs a time at least 15 minutes ahead
(`notify.REQUEST_MIN_AHEAD`): for a search made for now, the API's `request_too_soon` message says so.

## Results

A card starts with the passenger's trip, as a timetable shows a connection: when they leave and
when they are there ("07:30 → 09:05"), with the day after it when that isn't the day they leave
("23:20 → 00:38 (Sat, 5 Dec)", `arrivalDay` in `app.js`, issue #118), how long that takes, and at the right its price for a seat,
with the train fare for the same distance under it. **A trip that starts on another day than the one searched says which**, on a line of its own
above its times ("Sat, 5 Dec", `startDay` in `app.js`): a search at 23:50 finds drives after
midnight and the first train of the morning, whose times alone read as tonight's. The same on
each row of public transport and in its summary line ("3 connections · Sat, 5 Dec 05:33 →
06:46"). The day is the search's own time's: for "Arrive by 01:00", a drive the evening before
says so too. Those times are the passenger's own, not the
car's: the car seldom passes at their door, and the walk to the pickup and from the drop-off is
part of the trip (the search's `starts`, `arrives` and `total_min`, see
[Search limits](search-limits.md#names-and-the-way-on-for-each-match)). A car that
passes at 16:15, 1.3 km from their start, makes a trip that starts at 15:55. On a phone (400 px or less) the times and the price are
a little smaller, and a price that still doesn't fit next to the times goes under them, on the
right, instead of the times running over it. A ride that leaves before the time they asked for
says so under that line, with a clock, in a warning's colours: "Leaves 25 min before the time you
asked for (08:00)" ([Search limits](search-limits.md)). Then one line says who drives them, in words that can't
be taken for anything else: after a car's sign in a circle, "Judith drives you from Zürich to
Bern", with the driver's small photo if they have one (the match's `driver_photo`, see
[Profiles](profiles.md)), else the first letter of their name, their name in bold and their
rating. Without a name (signed out): "A driver takes you from … to …". The places are the towns
of the stops near which the car picks them up and drops them ("Zürich" for "Zürich,
Bahnhofquai/HB"; the full names when both are in the same town). How far the car passes from
their own start and destination is in the details; the card itself says it only beyond 1 km
(`FAR_GAP_KM`), where the trip doesn't end at the door: with the walk the trip's times count
there ("20 min on foot to the pickup (1.3 km)"), or, too far to walk, the distance alone. A click
opens the details: the trip's steps with their times, the walk to the pickup ("15:55 → 16:15, On
foot to the pickup, about 20 min", with a link to the way on Google Maps), the ride between the
stops by their full names ("By car" without them), and the walk from the drop-off; then the
drive's own route and departure, the other ways on from the drop-off and, where an end is too far
to walk to, the way there (see [Search limits](search-limits.md)), how far the trip is from the
time asked for ("on time", "15 min earlier"), public transport legs, the driver's profile and
"Show on map".

Demo rides open their details and show on the map like any ride, but they can't be booked. Where
a ride has its button, a demo ride's card says so, open or not: the "Demo" label and "A fictional
example: it can't be booked."

A card looks like something to choose: an arrow at the end of its first line says it opens (it
turns when the card is open), pointing at the card outlines it, and "Request a seat" ("Sign in to
request a seat" without an account) is a filled button.

Under the rides, asking the drivers is a tinted panel of its own: the question "Nothing that suits
you?", what asking does in one short sentence, and the filled button "Ask drivers for this ride".
When no ride is found, the page says so with a small picture
([icons/no-rides.svg](../frontend/icons/no-rides.svg)), and the same sentence and button follow
straight on the page, without the question.

Public transport for the same trip is one line under that ("3 connections · 12:27 → 16:22 · 3 h 55
min": the times of the connection to take, the next to leave or, to arrive by a time, the last
that gets there), opened on a click: the stations, the ticket's price, and a row per connection,
as plain text (times, transfers, the lines and who runs them) with a link to its tickets. An
arrival on another Swiss day than the departure names the day ("16:23 → 07:37 (Sat, 5 Dec)"). The page
shows no operator's logo.

The passenger's bookings and ride requests are listed below the search only when there are any.

### In steps

Finding the drives waits for nothing; public transport and the rides combined with it wait for
the timetable service, a second or more. So the page asks for a search in three parts and shows
each as it arrives:

1. `POST /api/match` with `"drives_only": true`: the drives, shown at once. Where the other two
   parts will be, the page says it is still searching: "Checking public transport…" for public
   transport (said for what it is: it can stand under "Nobody is driving this way"), "Looking
   for rides combined with public transport…" under the drives. Without a drive, it says
   "Searching…" and not yet that nobody is driving that way.
2. `POST /api/match/transit`, sent with the first: `{"transit_option": ...}`, the line of public
   transport for the same trip.
3. `POST /api/match/combined`, sent once the drives are there, with their ids as `exclude_ids`:
   `{"combined_matches": [...]}` ([A ride and public transport](combined-trips.md)). When they
   arrive, the drives' cards stay as they are (one may be open); only without a drive does the
   page now say what it found, or that nobody is driving that way.

A ticket's price that the server is still asking for comes after that, by itself: the card says
"Loading the price…" until it is there ([Train fares](train-fares.md#a-price-that-is-still-loading)).

The two endpoints ([backend/routes/match_parts.py](../backend/routes/match_parts.py)) take the body
of `/api/match` and give what it gives for their part; like it they are public (who drives is for
signed-in users) and answer 400 `invalid_time` for a time that isn't one. A part that fails shows
as nothing found. Asked for at the same time, they ask the timetable service once for what they
share: its cache answers a question that is already being asked with the same answer. `/api/match`
without `drives_only` still answers with everything at once.

## Without an account

The page is public: a visitor searches and sees the rides, their prices and the drivers' ratings.
The drivers' names, photos and profiles come with signing in (see [Sign-in and accounts](sign-in.md)); on a
card, "Sign in to request a seat" replaces "Request a seat", and it and "Ask drivers for this ride"
lead to the sign-in page. The recent places, bookings and ride requests are a signed-in user's.

## The last trip is remembered

When a search starts, its start, destination, "Leave at" or "Arrive by" and the time (when the
passenger chose one) are kept in the browser's local storage (`rideandrail.trip`), on the device
only, for 24 hours. The search page that shows with empty fields takes the trip back and searches
it again, once: after a reload, on the next visit that day, and in the tab the emailed sign-in link opens,
where the rides then show with what a signed-in user sees. Signing out, deleting the account or a
session that has ended clear the page and forget the trip (a shared computer doesn't show the last
person's search). A time that has passed isn't restored: the search is for now. The
[privacy page](../frontend/privacy.html) says what is kept. `rememberTrip`, `restoreTrip` and
`clearTrip` in `passenger.js`.

## The map

In passenger mode (every page: the search, the inbox, the account) the map is
not on the page. It keeps its size while hidden (`visibility: hidden`, not `display: none`), so
routes are drawn and framed on it as before, and it opens over the page when something is shown
on it: "Show on map" on a match, a click on a booking or a ride request, "Pick on
map" in a field. `revealMap()` in `app.js` does that (`openMap`); the button, a click beside the
map and Escape close it (`closeMap`), and so does a change of page. On phones it takes the whole
screen. Its tiles are only loaded while it can be seen.

In driver mode nothing changes: the map is beside the form, above it on phones. Leaflet draws its
tiles and controls from the nearest positioned element, and only positions the map itself when it
is created unpositioned, which it isn't (the page starts in passenger mode); so `#map` is
`position: relative` in `style.css`, for the map to hold its tiles in driver mode too.
