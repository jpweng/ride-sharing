"""
Upcoming drives that fit a passenger's trip: loads the drives that can
reach the pickup in the time window, and their routes only for those that
can pass near both ends, then matches them (see matching.py). Used by
/api/match and by ride requests (notify.py).

Two things keep that short with a week of demo drives in the database
(tens of thousands in a search's time window): the database leaves out
most of the drives that can't pass near both ends (db.list_drives'
passing_near), and the routes, once read and thinned out for matching, are
kept for the next searches (prepared_routes).

The passenger gives a start, a destination and a time (when to leave, or
when to arrive: time_kind, see matching.py), nothing else: how
far a drive may pass from each end and how far from their time it may be
are fixed here (SEARCH_RADIUS_KM, SEARCH_TIME_TOLERANCE_MIN), wide enough
to show what there is. The results are one list: the best ones, those
closest to their time and to both ends (matching.py's score), given in the
order of their time as a timetable gives its connections (kept_time_first).
First the drives that keep the time asked for, the earliest first; then
those that leave before a time to leave at, the closest to it first.

When no drive that can be booked passes that near, a search looks further
(matches_for_search): the bookable drives passing within WIDER_RADIUS_KM
of both ends join the list, marked "wider". The rest of the way is the
passenger's to cover; transit_legs.py proposes public transport for it.

Near is near by road too (matches_for_search, road_gaps.py): a drive whose
route passes within the radius of an end of the trip, in a straight line,
but more than twice as far from it by road is left out. Across a mountain
or a lake the straight line says little.

Every drive returned says whether it can be booked ("bookable"): demo
drives can't, they're fictional. With demo drives off (demo_drives.enabled),
they're left out altogether.
"""
import os
import threading
import time
from collections import OrderedDict
from datetime import datetime, timedelta

import database as db
import demo_drives
import matching
import road_gaps

# Searches running at once. A search is Python work (one CPU at a time, the
# GIL) and holds ~30-50 MB of parsed routes while it runs. In the load test
# (loadtest/), 40 at once took the app to 1.6 GB, and even two at once cost
# twice the CPU each (their threads keep taking the GIL from each other
# around SQLite calls). One at a time, the others wait their turn, ~0.2 s
# each, and the server does the most searches per second.
SEARCH_CONCURRENCY = int(os.environ.get("SEARCH_CONCURRENCY", "1"))
_search_slots = threading.BoundedSemaphore(SEARCH_CONCURRENCY)


# Routes ready for matching (matching.prepare_route), kept between searches:
# reading a stored route and thinning it out is most of what a search
# computes, and the drives of a demo trip all share one. The last
# ROUTES_KEPT used, each for ROUTES_KEPT_S at most (a demo trip's route can
# be fetched again, maintenance.py). About 40 KB each on average.
ROUTES_KEPT = 400
ROUTES_KEPT_S = 3600.0
_routes = OrderedDict()
_routes_lock = threading.Lock()


def route_key(drive: dict):
    """What tells one stored route from another before they are loaded: demo
    drives between the same two places share theirs, a posted drive has its own."""
    if drive.get("is_demo"):
        return (drive["origin_lat"], drive["origin_lon"], drive["destination_lat"], drive["destination_lon"],
                drive.get("route_distance_m"))
    return drive["id"]


def prepared_routes(drives: list[dict]) -> dict[int, list]:
    """
    drive id -> its route as matching.prepare_route() gives it, for each of
    `drives` (without their geometry, as db.list_drives gives them). Drives
    that share a route (route_key) get the same list: nobody changes it.
    Only the routes not kept from an earlier search are read.
    """
    now = time.monotonic()
    routes, missing = {}, {}
    with _routes_lock:
        for d in drives:
            key = route_key(d)
            kept = _routes.get(key)
            if kept is not None and kept[0] > now:
                _routes.move_to_end(key)
                routes[d["id"]] = kept[1]
            else:
                missing.setdefault(key, []).append(d)
    if missing:
        geometries = db.route_geometries([same[0]["id"] for same in missing.values()])
        prepared = {
            key: matching.prepare_route(geometries.get(same[0]["id"]), same[0]) for key, same in missing.items()
        }
        with _routes_lock:
            for key, route in prepared.items():
                _routes[key] = (now + ROUTES_KEPT_S, route)
                _routes.move_to_end(key)
            while len(_routes) > ROUTES_KEPT:
                _routes.popitem(last=False)
        for key, same in missing.items():
            for d in same:
                routes[d["id"]] = prepared[key]
    return routes


def with_bookable(drive: dict) -> dict:
    """The drive, marked as bookable unless it's a fictional demo drive."""
    drive["bookable"] = not drive.get("is_demo")
    return drive


# What a search covers: drives whose route passes within this distance of
# the passenger's start and of their destination, with a pickup within this
# long of their time. Ride requests keep the same limits.
SEARCH_RADIUS_KM = 10.0
SEARCH_TIME_TOLERANCE_MIN = 240

# How far a search looks when nothing bookable passes within
# SEARCH_RADIUS_KM: a drive worth a train or bus ride to its pickup. Further
# than this, the way to the car is a trip of its own. (A match's two gaps
# together must also stay shorter than the trip itself, see matching.py.)
WIDER_RADIUS_KM = 30.0


def upcoming_matches(
    origin: tuple[float, float],
    destination: tuple[float, float],
    requested_time: str,
    pickup_radius_km: float = SEARCH_RADIUS_KM,
    dropoff_radius_km: float = SEARCH_RADIUS_KM,
    time_tolerance_min: float = SEARCH_TIME_TOLERANCE_MIN,
    max_results: int = matching.MAX_RESULTS,
    include_demo: bool = True,
    time_kind: str = "depart",
    by_road: bool = False,
) -> list[dict]:
    """The upcoming drives that serve the trip, the best first; by default
    within a search's fixed limits (a ride request passes its own, kept
    from when it was made). `by_road`: only those that pass near both ends
    by road too (road_gaps.py)."""
    with _search_slots:
        matches = _upcoming_matches(
            origin, destination, requested_time,
            pickup_radius_km, dropoff_radius_km, time_tolerance_min, max_results, include_demo, time_kind,
            by_road,
        )
    if not by_road:
        return matches
    # The routing server is asked outside the search's slot: the next search
    # doesn't wait for its answer.
    ends = ((origin, road_gaps.max_road_km(pickup_radius_km), "pickup"),
            (destination, road_gaps.max_road_km(dropoff_radius_km), "dropoff"))
    near = road_gaps.near_by_road(
        matches, lambda m: [(own, max_km, m["_route"], m[end]) for own, max_km, end in ends], enough=max_results)
    for m in near:
        route = m.pop("_route")
        if "route_geometry" not in m:
            m["route_geometry"] = matching.route_geometry(route)
    return near


# A trip keeps the time asked for when it leaves less than this before a
# time to leave at, or arrives less than this after a time to arrive by.
# The same few minutes below which its card says nothing about its time
# (the page's MINUTE_STEP, frontend/asked_time.js).
ON_TIME_MIN = 5


def keeps_asked_time(starts: str, arrives: str, requested_time: str, time_kind: str) -> bool:
    """Whether a trip from `starts` to `arrives` (as its card shows them, to
    the minute) is one the passenger asked for: not leaving ON_TIME_MIN or
    more before a time to leave at, nor arriving that much after a time to
    arrive by. Leaving later, or arriving earlier, is what they asked."""
    asked = matching._naive(requested_time)
    off = matching._naive(arrives) - asked if time_kind == "arrive" else asked - matching._naive(starts)
    # Rounded as the page rounds it: half a minute up.
    return off.total_seconds() / 60.0 < ON_TIME_MIN - 0.5


def kept_time_first(trips: list[dict], requested_time: str, time_kind: str,
                    times=lambda trip: (trip["pickup"]["time"], trip["dropoff"]["time"])) -> list[dict]:
    """The same trips in the order a search gives them, as a timetable
    does. `times`: a trip's start and end, by default a drive's pickup and
    drop-off.

    For a time to leave at: those that keep it, the earliest to leave
    first; then those that leave before it, the closest to it first (the
    latest to leave). For a time to arrive by: those that are there by
    then, the latest to arrive first (the one to take); then those that
    arrive after it, the closest to it first. Two at the same time stay in
    the order they were in."""
    def place(trip: dict) -> tuple:
        starts, arrives = times(trip)
        kept = keeps_asked_time(starts, arrives, requested_time, time_kind)
        own = matching._naive(arrives if time_kind == "arrive" else starts).timestamp()
        # Towards the time asked for from before it, away from it after it.
        forwards = kept != (time_kind == "arrive")
        return (not kept, own if forwards else -own)

    return sorted(trips, key=place)


def matches_for_search(
    origin: tuple[float, float],
    destination: tuple[float, float],
    requested_time: str,
    time_kind: str = "depart",
) -> list[dict]:
    """A passenger's search: the drives within SEARCH_RADIUS_KM, the best
    first, each marked "wider": False. When none of them can be booked, the
    bookable drives passing further away, within WIDER_RADIUS_KM, are added
    ("wider": True), in the same order of merit. Which drives is decided by
    merit alone; they are then given in the order of their time
    (kept_time_first)."""
    return kept_time_first(_matches_for_search(origin, destination, requested_time, time_kind), requested_time, time_kind)


def _matches_for_search(origin: tuple[float, float], destination: tuple[float, float],
                        requested_time: str, time_kind: str) -> list[dict]:
    matches = upcoming_matches(origin, destination, requested_time, time_kind=time_kind, by_road=True)
    for m in matches:
        m["wider"] = False
    if any(m["bookable"] for m in matches):
        return matches
    # Demo drives are left out of the wider look: there are thousands, and
    # a fictional drive 25 km away helps nobody.
    wider = upcoming_matches(
        origin, destination, requested_time,
        pickup_radius_km=WIDER_RADIUS_KM, dropoff_radius_km=WIDER_RADIUS_KM, include_demo=False,
        time_kind=time_kind, by_road=True,
    )
    for m in wider:
        m["wider"] = True
    matches = sorted(matches + wider, key=matching.merit)
    return matches[:matching.MAX_RESULTS]


def _upcoming_matches(
    origin, destination, requested_time,
    pickup_radius_km, dropoff_radius_km, time_tolerance_min, max_results, include_demo=True,
    time_kind="depart", by_road=False,
) -> list[dict]:
    """upcoming_matches() without the roads. With `by_road`, every drive
    that serves the trip, not the best `max_results` alone: which of them
    are near by road isn't known yet. Each has its route as "_route", for
    asking; only the best `max_results` have the map's copy of it
    ("route_geometry", large) meanwhile."""
    # Only drives that can reach the pickup (or, for a time to arrive by,
    # the drop-off) near the requested time (matching filters on that time
    # exactly): there are tens of thousands of demo drives a week.
    asked = datetime.fromisoformat(requested_time).replace(tzinfo=None)
    tolerance = timedelta(minutes=time_tolerance_min + 1)
    drives = db.list_drives(
        upcoming_only=True,
        with_geometry=False,
        departing_from=(asked - tolerance - timedelta(hours=matching.MAX_DRIVE_HOURS)).isoformat(timespec="minutes"),
        departing_until=(asked + tolerance).isoformat(timespec="minutes"),
        include_demo=include_demo and demo_drives.shown(),
        # Left out by the database already: most of those that can't pass near both ends.
        passing_near=[(*origin, pickup_radius_km), (*destination, dropoff_radius_km)],
    )
    # Routes (large) only for the drives that can pass near both ends.
    candidates = [
        d for d in drives
        if d["seats_available"] > 0
        and matching.could_pass_near(d, origin, pickup_radius_km)
        and matching.could_pass_near(d, destination, dropoff_radius_km)
    ]
    routes = prepared_routes(candidates)
    matches = [with_bookable(m) for m in matching.find_matches(
        candidates, origin, destination, requested_time,
        pickup_radius_km=pickup_radius_km,
        dropoff_radius_km=dropoff_radius_km,
        time_tolerance_min=time_tolerance_min,
        max_results=None if by_road else max_results,
        time_kind=time_kind,
        routes=routes,
    )]
    if by_road:
        for m in matches:
            m["_route"] = routes[m["id"]]
        for m in matches[max_results:]:
            del m["route_geometry"]
    return matches
