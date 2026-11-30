"""
Near by road, not only as the crow flies.

A search finds the drives whose route passes within its radius of the
passenger's start and of their destination, in a straight line (matching.py,
combined.py). In the mountains or across a lake that says little: from the
motorway near Saxon, Verbier is 8 km away and 39 km of road. So a drive that
passes more than NEAR_KM from one of the passenger's places is kept only
when the road between the two is at most ROAD_FACTOR times that radius:
20 km for a search's 10 km (max_road_km).

The road is measured from the car's route to the passenger's place, with
OSRM's `table` (matching.osrm_table): the same road the other way for a
pickup, give or take a one-way street. Not from the closest point alone: on
a motorway that is seldom where a car can leave it. 5 km from Burgdorf, the
closest point of the A1 is 27 km of road from it, by the next exit; 2 km
before, it is 7 km. The shortest way from that point and from those up to
10 km before it on the route (BACK_KM) is the one that counts.

Drives on the same route pass at the same place: it is asked about once,
PLACES_PER_CALL places a call, and only as far down the list as the caller
needs (`enough`). What isn't known stays: without the routing server, or for
a place it has no road to, the straight line is all there is to go by and no
drive is left out for it. A search has MAX_CALLS calls: the places of the
drives past those are left out, not known to be near.

The same measure says how far by car a drop-off is from the passenger's
destination, on a drive's card (shortest_roads, for meeting_points.py):
from the points of the route the passenger rides, not before their pickup.
"""
import logging

import matching

logger = logging.getLogger("uvicorn.error")

# By road, a drive may pass this many times as far from the passenger's place
# as the search looks in a straight line.
ROAD_FACTOR = 2.0

# Closer than this in a straight line, nothing is asked: the car is there.
NEAR_KM = 1.0

# Where the road is measured from: the point of the route closest to the
# passenger's place, and those this many km before it.
BACK_KM = (0.0, 2.0, 4.0, 6.0, 8.0, 10.0)

# One call asks about this many places: 96 points, and OSRM's table takes 100.
PLACES_PER_CALL = 16
# And a search asks this many times at most.
MAX_CALLS = 6


def max_road_km(radius_km: float) -> float:
    """How far by road a drive may pass from a place a search looks
    `radius_km` around."""
    return ROAD_FACTOR * radius_km


def _point_at(route: list, km: float) -> tuple[float, float]:
    """The point `km` along `route` (matching.prepare_route)."""
    for (lat1, lon1, km1), (lat2, lon2, km2) in zip(route, route[1:]):
        if km <= km2:
            share = min(1.0, max(0.0, (km - km1) / (km2 - km1))) if km2 > km1 else 0.0
            return (lat1 + share * (lat2 - lat1), lon1 + share * (lon2 - lon1))
    return (route[-1][0], route[-1][1])


def _measured_from(route: list | None, point: dict, from_km: float = 0.0) -> list[tuple[float, float]]:
    """The points of `route` the road is measured from, for the place where
    it passes closest (`point`: {lat, lon}): one per BACK_KM, none of them
    before `from_km` along it. Without a route, the point alone."""
    here = (point["lat"], point["lon"])
    if not route:
        return [here]
    at = matching.nearest_on_route(route, here)
    km = at["route_km"] if at else 0.0
    # Not further back than `from_km`: the last one is from there.
    before = []
    for back in BACK_KM[1:]:
        before.append(max(from_km, km - back))
        if before[-1] <= from_km:
            break
    return [here] + [_point_at(route, at_km) for at_km in before if at_km < km]


def _roads(places: list[tuple], own: tuple[float, float]) -> list[tuple[float, float] | None] | None:
    """One call: for each of `places` ((route, point, from_km)), the
    shortest road to `own` from the points it is measured from, as (km,
    minutes), or None for a place the routing server has no road from. None
    when it doesn't answer."""
    measured = [_measured_from(route, point, from_km) for route, point, from_km in places]
    try:
        table = matching.osrm_table([source for sources in measured for source in sources], own)
    except Exception:
        logger.warning("road gaps: OSRM table lookup failed", exc_info=True)
        table = None
    if table is None:
        return None
    roads, first = [], 0
    for sources in measured:
        rows = [row for row in table[first:first + len(sources)] if row]
        first += len(sources)
        shortest = min(rows, key=lambda row: row[0], default=None)
        roads.append((shortest[0] / 1000.0, shortest[1] / 60.0) if shortest else None)
    return roads


def _near(places: list[tuple], own: tuple[float, float]) -> list[bool] | None:
    """One call: for each of `places` ((route, point, max km by road)),
    whether the road from there to `own` is short enough. None when the
    routing server doesn't answer."""
    roads = _roads([(route, point, 0.0) for route, point, _ in places], own)
    if roads is None:
        return None
    # No road known: it stays.
    return [road is None or road[0] <= max_km for road, (_, _, max_km) in zip(roads, places)]


def shortest_roads(places: list[tuple], own: tuple[float, float]) -> list[tuple[float, float] | None] | None:
    """
    How far by car `own` (lat, lon) is from each of `places`, as (km,
    minutes), or None for a place without a road to it; None when the
    routing server doesn't answer. A place is (route, point, from_km): the
    car is at `point` ({lat, lon}) on `route` (matching.prepare_route, or
    None: the point alone is measured from) and may leave it before, as the
    module says, but not before `from_km` along it. The same place is asked
    about once, PLACES_PER_CALL places a call.
    """
    asked, keys = {}, []
    for route, point, from_km in places:
        key = (id(route), round(point["lat"], 4), round(point["lon"], 4), round(from_km, 1))
        asked.setdefault(key, (route, point, from_km))
        keys.append(key)
    distinct, roads = list(asked), {}
    for first in range(0, len(distinct), PLACES_PER_CALL):
        some = distinct[first:first + PLACES_PER_CALL]
        answers = _roads([asked[key] for key in some], own)
        if answers is None:
            return None
        roads.update(zip(some, answers))
    return [roads[key] for key in keys]


def near_by_road(items: list, ends, enough: int | None = None) -> list:
    """
    Those of `items` (the most wanted first) that are near by road, in the
    same order; the first `enough` of them when given, and then no more is
    asked than those need.

    `ends(item)`: what has to be near for it, as [(own, max_km, route,
    point), ...]: `route` (matching.prepare_route) passes closest to the
    passenger's place `own` (lat, lon) at `point` ({lat, lon, gap_km}), and
    may be `max_km` of road from it. An end within NEAR_KM isn't asked about.
    """
    wanted = []   # per item, the places to ask about
    places = {}   # place -> (route, point, max_km), in the order first met
    for item in items:
        mine = []
        for own, max_km, route, point in ends(item):
            if point["gap_km"] <= NEAR_KM:
                continue
            place = (own, id(route), round(point["lat"], 4), round(point["lon"], 4), max_km)
            places.setdefault(place, (route, point, max_km))
            mine.append(place)
        wanted.append(mine)

    near, calls = {}, 0
    while True:
        kept, unknown = [], None
        for item, mine in zip(items, wanted):
            unknown = next((place for place in mine if place not in near), None)
            if unknown is not None:
                break
            if all(near[place] for place in mine):
                kept.append(item)
                if enough and len(kept) >= enough:
                    break
        if unknown is None:
            return kept
        if calls >= MAX_CALLS:
            # Not known to be near: left out.
            near.update((place, False) for place in places if place not in near)
            continue
        # The next places around the same end of the trip, the first unknown one first.
        own = unknown[0]
        asked = [place for place in places if place not in near and place[0] == own][:PLACES_PER_CALL]
        answers = _near([places[place] for place in asked], own)
        calls += 1
        if answers is None:
            # No answer: nothing more will be known, and what isn't stays.
            near.update((place, True) for place in places if place not in near)
        else:
            near.update(zip(asked, answers))
