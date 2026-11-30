"""
Swiss public transport integration via transport.opendata.ch.

transport.opendata.ch is a free, unofficial, no-API-key-required API built
on the same data SBB and the other Swiss operators publish (it covers
trains, trams, buses, boats -- the whole country, not just SBB). That
makes it a good fit for a prototype: real Swiss transit data, zero
registration friction.

Two things are exposed here:
  - resolve_station(lat, lon, place_name): resolve a passenger's endpoint
    to a stop -- the town's train station if they picked a town by name,
    else the nearest stop -- since the connections endpoint works on
    station names, not coordinates.
  - get_connections(from_station, to_station, when): journey options
    between two stations, with the operator of each leg and an SBB
    booking link.

Both fail soft (return None / []) on any network or parsing error, so the
rest of the app can treat "no transit data available" as a normal case --
useful both for genuine outages and for this build sandbox, which does not
have outbound access to this host.
"""
import os
import re
import threading
import time

import requests
from datetime import datetime
from urllib.parse import urlencode

import fares
import matching
import operators

# TRANSPORT_API_URL points it elsewhere, e.g. at the load test's stand-in
# (loadtest/stub_upstreams.py), which must never load the real API.
TRANSPORT_API_BASE = os.environ.get("TRANSPORT_API_URL", "https://transport.opendata.ch/v1").rstrip("/")
REQUEST_TIMEOUT_S = 6

# Answers are kept for a while: at an event, many people ask the same
# questions (the venue's stop, the connections from the same drop-offs) at
# once, and the API throttles a client asking the same question every few
# seconds. Stops barely change; connections carry live delays.
STOPS_TTL_S = 6 * 3600
CONNECTIONS_TTL_S = 5 * 60
CACHE_MAX_ENTRIES = 4000


class _TtlCache:
    """A small thread-safe cache of successful answers, oldest dropped first."""

    def __init__(self, max_entries: int):
        self.max_entries = max_entries
        self.entries = {}
        self.asking = {}
        self.lock = threading.Lock()

    def fetch(self, key, ask, ttl_s: float):
        """
        The cached answer for `key`, or ask()'s, kept for `ttl_s`. The same
        question asked at the same time (the parts of one search, each in
        its own request) is asked once: the others wait for that answer.
        When it fails (ask() raises), they ask in their turn.
        """
        while True:
            with self.lock:
                hit = self.entries.get(key)
                if hit is not None and hit[0] >= time.monotonic():
                    return hit[1]
                answered = self.asking.get(key)
                if answered is None:
                    answered = self.asking[key] = threading.Event()
                    break
            answered.wait(REQUEST_TIMEOUT_S * 2)
        try:
            value = ask()
            self.put(key, value, ttl_s)
            return value
        finally:
            with self.lock:
                self.asking.pop(key, None)
            answered.set()

    def get(self, key):
        with self.lock:
            hit = self.entries.get(key)
            if hit is None or hit[0] < time.monotonic():
                return None
            return hit[1]

    def put(self, key, value, ttl_s: float):
        with self.lock:
            self.entries.pop(key, None)
            self.entries[key] = (time.monotonic() + ttl_s, value)
            while len(self.entries) > self.max_entries:
                del self.entries[next(iter(self.entries))]

    def clear(self):
        with self.lock:
            self.entries.clear()
            self.asking.clear()


_cache = _TtlCache(CACHE_MAX_ENTRIES)

# How far a town's train station may be from the point geo.admin gives for
# that town (the municipality's centroid) and still count as "its" station.
# Guards against same-named places elsewhere in the country.
PLACE_STATION_MAX_KM = 10.0

# How far a stop may be from a point of interest of the same name (the main
# station's entry in the map data sits at one of its entrances, not in the
# middle of the station).
POI_STATION_MAX_M = 500.0

# SBB's timetable takes stops as "<name>_I<station id>" joined by "~", the
# date as YYYY-MM-DD and the time as HH_MM (verified against the live site:
# it opens with the journey prefilled, priced and bookable). One SBB ticket
# covers every Swiss operator on the journey, so this is the booking link
# even for connections that don't involve SBB itself.
SBB_TIMETABLE_URL = "https://www.sbb.ch/en"


def _nearby_stops(lat: float, lon: float) -> list[dict]:
    """
    Real public transport stops near a coordinate, closest first.

    The /locations endpoint's first hit is usually a bare "this coordinate as
    a street address" pseudo-result (e.g. "En Moillesaulaz 1, 1844 Villeneuve
    (VD)") rather than a stop. It has no station id -- and, depending on the
    API's mood, may or may not have a coordinate -- and /connections can't
    route from it (it just returns no connections). Only entries with an id
    are actual stops, so everything else is dropped here.
    Note: this API's `x`/`y` query params are (lat, lon), not (lon, lat).
    Raises on network/parse errors; callers fail soft. Cached by the
    coordinate rounded to ~10 m.
    """
    def ask() -> list[dict]:
        resp = requests.get(
            f"{TRANSPORT_API_BASE}/locations",
            params={"x": lat, "y": lon, "type": "coordinate"},
            timeout=REQUEST_TIMEOUT_S,
        )
        resp.raise_for_status()
        stops = []
        for station in resp.json().get("stations", []):
            coordinate = station.get("coordinate") or {}
            if not station.get("id") or coordinate.get("x") is None or coordinate.get("y") is None:
                continue
            stops.append(station)
        return stops

    return _cache.fetch(("stops", round(lat, 4), round(lon, 4)), ask, STOPS_TTL_S)


def _named_station(station: dict, distance_m: float | None) -> dict:
    return {
        "id": station.get("id"),
        "name": station.get("name"),
        "lat": station["coordinate"]["x"],
        "lon": station["coordinate"]["y"],
        "distance_m": distance_m,
    }


def nearest_named_station(lat: float, lon: float) -> dict | None:
    """
    Resolve a coordinate to the nearest public transport stop, as
    {id, name, lat, lon, distance_m}, or None.
    """
    try:
        stops = _nearby_stops(lat, lon)
    except (requests.RequestException, ValueError, KeyError, TypeError):
        return None
    if not stops:
        return None
    return _named_station(stops[0], stops[0].get("distance"))


def _search_stations(query: str) -> list[dict]:
    def ask() -> list[dict]:
        resp = requests.get(
            f"{TRANSPORT_API_BASE}/locations",
            params={"query": query, "type": "station"},
            timeout=REQUEST_TIMEOUT_S,
        )
        resp.raise_for_status()
        return resp.json().get("stations", [])

    return _cache.fetch(("search", query), ask, STOPS_TTL_S)


# geo.admin's canton after a town's name: "Bern (BE)". Anchored at the end
# and without a run of spaces in front (the name is stripped afterwards): the
# time it takes doesn't grow with the spaces a name may contain.
CANTON_SUFFIX = re.compile(r"\([A-Z]{2}\)$")


def station_for_place(place_name: str, lat: float, lon: float) -> dict | None:
    """
    The station of a town/municipality the user picked by name (e.g.
    "Villeneuve (VD)"), rather than whichever stop happens to be nearest the
    municipality's centroid -- someone who types a town means "from there",
    and in Switzerland that's the train station.

    Searches stations by name and takes the first *train* station in the
    API's relevance order, which puts the main station first ("Davos Platz"
    before "Davos Dorf", "Zürich HB" before the rest), restricted to
    stations within PLACE_STATION_MAX_KM of the given point so a same-named
    town elsewhere can't win. The search runs on the bare name first:
    geo.admin's canton suffix ("Bern (BE)") throws the API's ranking off
    (it ranks tram stops and "Wabern bei Bern" above Bern station). Towns
    with no train station (Saas-Fee) get their first bus/tram/boat stop by
    name instead -- cable cars are skipped, they're usually up a mountain.
    None if nothing matches (or the API is unreachable), so callers can fall
    back to the nearest stop.
    """
    bare_name = CANTON_SUFFIX.sub("", place_name.rstrip()).strip()
    queries = [bare_name] if bare_name == place_name else [bare_name, place_name]

    fallback = None
    for query in queries:
        try:
            stations = _search_stations(query)
        except (requests.RequestException, ValueError, KeyError, TypeError):
            return fallback
        for station in stations:
            coordinate = station.get("coordinate") or {}
            if not station.get("id") or coordinate.get("x") is None or coordinate.get("y") is None:
                continue
            distance_km = matching.haversine_km(lat, lon, coordinate["x"], coordinate["y"])
            if distance_km > PLACE_STATION_MAX_KM:
                continue
            if station.get("icon") == "train":
                return _named_station(station, round(distance_km * 1000.0))
            if fallback is None and station.get("icon") != "cableway":
                fallback = _named_station(station, round(distance_km * 1000.0))
    return fallback


def station_for_poi(poi_name: str, lat: float, lon: float) -> dict | None:
    """
    The stop a point of interest the user picked by name is, when it is one
    ("Zürich HB, Zurich" -> "Zürich HB"). The coordinate query would return
    whichever stop happens to be listed first near the point (a lake pier
    next to the main station), so the part of the label before the comma is
    searched by name instead. A stop counts only when its name starts with
    that part and it lies within POI_STATION_MAX_M of the point; a train
    station wins over other stops. None otherwise, so callers fall back to
    the nearest stop.
    """
    name = poi_name.split(",")[0].strip().casefold()
    if not name:
        return None
    try:
        stations = _search_stations(poi_name.split(",")[0].strip())
    except (requests.RequestException, ValueError, KeyError, TypeError):
        return None
    fallback = None
    for station in stations:
        coordinate = station.get("coordinate") or {}
        if not station.get("id") or coordinate.get("x") is None or coordinate.get("y") is None:
            continue
        if not (station.get("name") or "").casefold().startswith(name):
            continue
        distance_m = matching.haversine_km(lat, lon, coordinate["x"], coordinate["y"]) * 1000.0
        if distance_m > POI_STATION_MAX_M:
            continue
        if station.get("icon") == "train":
            return _named_station(station, round(distance_m))
        if fallback is None and station.get("icon") != "cableway":
            fallback = _named_station(station, round(distance_m))
    return fallback


def resolve_station(
    lat: float, lon: float, place_name: str | None = None, poi_name: str | None = None,
) -> dict | None:
    """
    The stop a passenger's journey should start/end at: the town's train
    station when they picked a town by name (place_name given), the stop
    of that name when they picked a point of interest (poi_name given),
    otherwise -- for a street address or a point on the map -- the nearest
    stop.
    """
    if place_name:
        station = station_for_place(place_name, lat, lon)
        if station:
            return station
    if poi_name:
        station = station_for_poi(poi_name, lat, lon)
        if station:
            return station
    return nearest_named_station(lat, lon)


def sbb_booking_url(from_name: str, from_id: str, to_name: str, to_id: str, departure_iso: str | None) -> str | None:
    """Link to this journey in SBB's timetable/ticket shop (see SBB_TIMETABLE_URL)."""
    if not (from_name and from_id and to_name and to_id):
        return None
    params = {"stops": f"{from_name}_I{from_id}~{to_name}_I{to_id}"}
    # departure_iso is the API's local Swiss time, e.g. "2026-10-18T18:57:00+0200".
    if departure_iso and len(departure_iso) >= 16:
        params["day"] = departure_iso[:10]
        params["time"] = departure_iso[11:16].replace(":", "_")
    params["moment"] = "dep"
    return f"{SBB_TIMETABLE_URL}?{urlencode(params, safe='/~,')}"


def get_connections(
    from_station: str, to_station: str, when_iso: str | None = None, limit: int = 3, arrive_by: bool = False,
) -> list[dict]:
    """
    Fetch up to `limit` journey options between two named stations.
    when_iso: ISO 8601 datetime string for the desired departure time, or,
    with arrive_by, the time to be there by (the journeys that arrive by
    then, the latest last); defaults to "now" (the API's own default) if
    omitted/unparseable.
    Returns [] if the API is unreachable or returns no connections. Answers
    are cached for CONNECTIONS_TTL_S.
    """
    params = {"from": from_station, "to": to_station, "limit": limit}
    if when_iso:
        try:
            dt = datetime.fromisoformat(when_iso)
            params["date"] = dt.strftime("%Y-%m-%d")
            params["time"] = dt.strftime("%H:%M")
            if arrive_by:
                params["isArrivalTime"] = 1
        except ValueError:
            pass

    def ask() -> list[dict]:
        resp = requests.get(f"{TRANSPORT_API_BASE}/connections", params=params, timeout=REQUEST_TIMEOUT_S)
        resp.raise_for_status()
        return _simplified(resp.json().get("connections", []), limit)

    try:
        return _cache.fetch(("connections", tuple(sorted(params.items()))), ask, CONNECTIONS_TTL_S)
    except (requests.RequestException, ValueError, KeyError):
        return []


def _leg_km(journey: dict) -> tuple[float | None, float | None]:
    """How far a leg goes, in km: along the stops it calls at, and in a
    straight line between its two ends. (None, None) without their
    coordinates. For the fare of the connection (fares.fare_for_connection)."""
    points = []
    for stop in journey.get("passList") or []:
        coordinate = (stop.get("station") or {}).get("coordinate") or {}
        lat, lon = coordinate.get("x"), coordinate.get("y")
        if isinstance(lat, (int, float)) and isinstance(lon, (int, float)):
            points.append((lat, lon))
    if len(points) < 2:
        return None, None
    path = sum(matching.haversine_km(*a, *b) for a, b in zip(points, points[1:]))
    return round(path, 1), round(matching.haversine_km(*points[0], *points[-1]), 1)


def _leg_end(journey: dict) -> dict | None:
    """Where a leg ends: the last stop it calls at, {id, name, lat, lon} as
    a station is resolved. None when the timetable doesn't say. For the
    fare of a connection priced in parts (fares.fare_in_parts)."""
    stops = journey.get("passList") or []
    station = (stops[-1].get("station") or {}) if stops else {}
    coordinate = station.get("coordinate") or {}
    if not station.get("id") or not station.get("name"):
        return None
    return {"id": station["id"], "name": station["name"], "lat": coordinate.get("x"), "lon": coordinate.get("y")}


def _simplified(connections: list, limit: int) -> list[dict]:
    """The API's connections as get_connections() gives them."""
    simplified = []
    for conn in connections[:limit]:
        try:
            from_dep = conn["from"]["departure"]
            to_arr = conn["to"]["arrival"]
            journeys = [sec["journey"] for sec in conn.get("sections", []) if sec.get("journey")]
            products = sorted({j["category"] for j in journeys if j.get("category")})
            legs = [
                {
                    "category": j.get("category"),
                    "number": j.get("number"),
                    "operator": operators.operator_info(j.get("operator")),
                    **dict(zip(("path_km", "straight_km"), _leg_km(j))),
                    "to_station": _leg_end(j),
                }
                for j in journeys
            ]
            # Each company once, in the order the passenger meets them.
            journey_operators = []
            for leg in legs:
                op = leg["operator"]
                if op and op["code"] not in {o["code"] for o in journey_operators}:
                    journey_operators.append(op)
            from_station = conn["from"].get("station") or {}
            to_station = conn["to"].get("station") or {}
            simplified.append({
                "departure": from_dep,
                "arrival": to_arr,
                "duration": conn.get("duration"),
                "transfers": conn.get("transfers"),
                "products": products,
                "legs": legs,
                "operators": journey_operators,
                "booking_url": sbb_booking_url(
                    from_station.get("name"), from_station.get("id"),
                    to_station.get("name"), to_station.get("id"),
                    from_dep,
                ),
            })
        except (KeyError, TypeError):
            continue
    return simplified


# To arrive by a time, a connection that leaves before the quickest one and
# takes this much longer isn't an option next to it: the timetable's answer
# for a village with a few buses a day includes leaving the evening before.
MUCH_LONGER_MIN = 60


def _leaves(connection: dict) -> datetime:
    return datetime.fromisoformat(connection["departure"])


def _minutes(connection: dict) -> float:
    return (datetime.fromisoformat(connection["arrival"]) - _leaves(connection)).total_seconds() / 60.0


def best_first_to_arrive_by(connections: list[dict]) -> list[dict]:
    """
    The connections that arrive by a time (the timetable gives the earliest
    first), the one that leaves last first: it is the one a passenger who
    wants to be there by then takes. Without those that leave before the
    quickest and take over MUCH_LONGER_MIN longer. Unchanged when a time
    can't be read.
    """
    try:
        quickest = min(connections, key=_minutes)
        kept = [
            c for c in connections
            if _leaves(c) >= _leaves(quickest) or _minutes(c) <= _minutes(quickest) + MUCH_LONGER_MIN
        ]
        return sorted(kept, key=_leaves, reverse=True)
    except (KeyError, TypeError, ValueError):
        return connections


def transit_option_for_trip(
    origin_lat: float, origin_lon: float,
    destination_lat: float, destination_lon: float,
    when_iso: str | None = None,
    origin_place: str | None = None,
    destination_place: str | None = None,
    arrive_by: bool = False,
    origin_poi: str | None = None,
    destination_poi: str | None = None,
) -> dict | None:
    """
    Convenience wrapper: resolve both ends to stations and fetch
    connections (with arrive_by, those that get there by `when_iso`, the one
    that leaves last first: best_first_to_arrive_by). origin_place /
    destination_place are the town names when the user picked a town rather
    than an address (see resolve_station).
    The result's `fare` is the ticket's price for the first connection, the
    one to take (fares.fare_for_connection: from OJP when configured, else
    the distance tariff along the connection; None when that has no
    reliable basis, on a mountain line for instance).
    Returns None if station lookup or connection search fails (e.g. no
    network access to transport.opendata.ch).
    """
    origin_station = resolve_station(origin_lat, origin_lon, origin_place, origin_poi)
    dest_station = resolve_station(destination_lat, destination_lon, destination_place, destination_poi)
    if not origin_station or not dest_station:
        return None

    connections = get_connections(origin_station["name"], dest_station["name"], when_iso, arrive_by=arrive_by)
    if not connections:
        return None
    if arrive_by:
        connections = best_first_to_arrive_by(connections)

    return {
        "from_station": origin_station["name"],
        "to_station": dest_station["name"],
        "connections": connections,
        "fare": fares.fare_for_connection(origin_station, dest_station, connections[0], when_iso),
    }
