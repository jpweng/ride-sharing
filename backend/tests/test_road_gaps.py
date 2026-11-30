"""
Near by road, not only as the crow flies (road_gaps.py): which drives stay,
what is asked of the routing server, and what a search and its combined
trips do with it. Offline: the routing server's table is faked.
"""
from datetime import date, timedelta

import database as db
import matching
import road_gaps
import search
from routes import match as match_routes

DAY = (date.today() + timedelta(days=2)).isoformat()

# A route due north along longitude 7.0, 100 km: one degree of latitude is about 111 km.
A, B = (46.0, 7.0), (46.9, 7.0)
ROUTE = matching.prepare_route(None, {"origin_lat": A[0], "origin_lon": A[1], "destination_lat": B[0], "destination_lon": B[1]})
OWN = (46.5, 7.1)   # the passenger's place, 7.7 km east of the route


def _end(lat=46.5, gap_km=7.7, route=ROUTE, max_km=20.0, own=OWN):
    return (own, max_km, route, {"lat": lat, "lon": 7.0, "gap_km": gap_km})


class Roads:
    """A fake matching.osrm_table: `km(lat, lon)` is the road from a point
    to the place asked about; every call is kept."""

    def __init__(self, monkeypatch, km):
        self.km, self.calls = km, []
        monkeypatch.setattr(matching, "osrm_table", self)

    def __call__(self, sources, target):
        self.calls.append((list(sources), target))
        answers = [self.km(lat, lon) for lat, lon in sources]
        return None if None in answers else [(km * 1000.0, km * 60.0) if km != "none" else None for km in answers]


def test_a_place_far_by_road_is_left_out(monkeypatch):
    # 39 km of road from the first drive's route, 12 from the second's.
    roads = Roads(monkeypatch, lambda lat, lon: 39.0 if lat < 46.6 else 12.0)
    items = [{"id": 1, "end": _end()}, {"id": 2, "end": _end(lat=46.8)}]
    assert [i["id"] for i in road_gaps.near_by_road(items, lambda i: [i["end"]])] == [2]
    # One call for the two places: each from its closest point and from 2 to 10 km before it.
    [(sources, target)] = roads.calls
    assert target == OWN and len(sources) == 2 * len(road_gaps.BACK_KM)
    assert [round(lat, 3) for lat, _ in sources[:6]] == [46.5, 46.482, 46.464, 46.446, 46.428, 46.41]


def test_the_road_counts_from_where_the_car_can_leave_its_route(monkeypatch):
    # From the closest point the next exit is far: 27 km. From 2 km before, 7 km.
    Roads(monkeypatch, lambda lat, lon: 27.0 if lat > 46.49 else 7.0)
    assert road_gaps.near_by_road(["drive"], lambda i: [_end()]) == ["drive"]


def test_twice_the_radius_by_road():
    assert (road_gaps.max_road_km(10.0), road_gaps.max_road_km(30.0)) == (20.0, 60.0)


def test_the_limit_is_the_ends_own(monkeypatch):
    Roads(monkeypatch, lambda lat, lon: 39.0)
    assert road_gaps.near_by_road(["drive"], lambda i: [_end(max_km=60.0)]) == ["drive"]
    assert road_gaps.near_by_road(["drive"], lambda i: [_end(max_km=20.0)]) == []


def test_every_end_has_to_be_near(monkeypatch):
    start = (46.1, 7.1)
    roads = Roads(monkeypatch, lambda lat, lon: 39.0 if lat < 46.3 else 5.0)
    both = lambda i: [_end(lat=46.1, own=start), _end()]  # noqa: E731
    assert road_gaps.near_by_road(["drive"], both) == []
    # A call for each end of the trip: the table has one place to go to.
    assert [target for _, target in roads.calls] == [start, OWN]


def test_within_a_km_nothing_is_asked(monkeypatch):
    roads = Roads(monkeypatch, lambda lat, lon: 39.0)
    assert road_gaps.near_by_road(["drive"], lambda i: [_end(gap_km=1.0)]) == ["drive"]
    assert roads.calls == []


def test_drives_on_the_same_route_are_asked_about_once(monkeypatch):
    roads = Roads(monkeypatch, lambda lat, lon: 39.0)
    assert road_gaps.near_by_road(list(range(50)), lambda i: [_end()]) == []
    assert [len(sources) for sources, _ in roads.calls] == [len(road_gaps.BACK_KM)]


def test_without_the_routing_server_every_drive_stays(monkeypatch):
    roads = Roads(monkeypatch, lambda lat, lon: None)
    items = [{"lat": 46.2 + i / 100.0} for i in range(40)]
    assert road_gaps.near_by_road(items, lambda i: [_end(lat=i["lat"])]) == items
    assert len(roads.calls) == 1   # and it isn't asked again for this search

    def boom(sources, target):
        raise RuntimeError("no routing")
    monkeypatch.setattr(matching, "osrm_table", boom)
    assert road_gaps.near_by_road(items, lambda i: [_end(lat=i["lat"])]) == items


def test_a_place_without_a_road_stays(monkeypatch):
    Roads(monkeypatch, lambda lat, lon: "none")
    assert road_gaps.near_by_road(["drive"], lambda i: [_end()]) == ["drive"]


def test_no_more_is_asked_than_the_first_ones_need(monkeypatch):
    # 60 drives, each on a route of its own, a little further east than the one before:
    # every third is far by road, and the first 20 near ones are in the first 32 places.
    def route(i):
        lon = 7.0 + i / 1000.0
        return matching.prepare_route([[lon, A[0]], [lon, B[0]]], {})

    def number(lon):
        return round((lon - 7.0) * 1000)

    roads = Roads(monkeypatch, lambda lat, lon: 39.0 if number(lon) % 3 == 0 else 5.0)
    items = [{"id": i, "route": route(i)} for i in range(60)]
    ends = lambda i: [(OWN, 20.0, i["route"], {"lat": 46.5, "lon": i["route"][0][1], "gap_km": 7.7})]  # noqa: E731
    kept = road_gaps.near_by_road(items, ends, enough=20)
    assert [i["id"] for i in kept] == [i for i in range(60) if i % 3][:20]
    assert len(roads.calls) == 2
    # Without that, every place is asked about, up to the search's calls: the others are left out.
    roads.calls.clear()
    monkeypatch.setattr(road_gaps, "MAX_CALLS", 3)
    kept = road_gaps.near_by_road(items, ends)
    assert len(roads.calls) == 3
    assert [i["id"] for i in kept] == [i for i in range(3 * road_gaps.PLACES_PER_CALL) if i % 3]


# --- A search's drives for the whole trip ----------------------------------------
# Two roads due north, 7.6 km apart, and a passenger from between them to
# between them: 3.8 km from each, as the crow flies.
VALLEY, OTHER_SIDE = 7.0, 7.1
FROM, TO = (46.05, 7.05), (46.85, 7.05)


def _drive(lon, at, name):
    return db.create_drive(
        driver_name=name, origin_name="South", origin_lat=A[0], origin_lon=lon,
        destination_name="North", destination_lat=B[0], destination_lon=lon,
        departure_time=f"{DAY}T{at}", seats_available=3, route_geometry=[[lon, A[0]], [lon, B[0]]],
        route_distance_m=100_000, route_duration_s=6000, route_source="osrm",
    )


def _a_mountain_between(monkeypatch):
    """From the road on the other side, the passenger's destination is 39 km
    of road away; from the valley's, 12 km. Their start is 5 km from both."""
    return Roads(monkeypatch, lambda lat, lon: 5.0 if lat < 46.4 else 39.0 if lon > 7.05 else 12.0)


def test_a_search_leaves_out_the_drives_far_by_road(isolated_db, monkeypatch):
    # The three closest to the time asked for are on the other side; 22 more in the valley.
    other_side = {_drive(OTHER_SIDE, at, "Other side") for at in ("07:55", "08:00", "08:05")}
    valley = [_drive(VALLEY, f"{8 + i // 6:02d}:{i % 6 * 10:02d}", "Valley") for i in range(22)]
    roads = _a_mountain_between(monkeypatch)
    found = search.matches_for_search(FROM, TO, f"{DAY}T08:00")
    # The 20 best of the valley's, those further down the list in the place of the ones left out.
    assert [m["id"] for m in found] == valley[:20]
    assert all(len(m["route_geometry"]) == 2 and "_route" not in m for m in found)
    # Each of these drives has a route of its own: 16 of them a call, for each end
    # of the trip, and no further down the list than the 20 need. The pickup is 5.6 km
    # up the route: measured from there, from 2 and 4 km before, and from its start.
    assert [(len(sources), target) for sources, target in roads.calls] == [
        (16 * 4, FROM), (16 * 6, TO), (9 * 4, FROM), (9 * 6, TO)]

    # Without the routing server, the straight line is all there is: they stay.
    monkeypatch.setattr(matching, "osrm_table", lambda sources, target: None)
    assert other_side <= {m["id"] for m in search.matches_for_search(FROM, TO, f"{DAY}T08:00")}


def test_a_ride_request_keeps_the_straight_line(isolated_db, monkeypatch):
    drive_id = _drive(OTHER_SIDE, "08:00", "Other side")
    roads = _a_mountain_between(monkeypatch)
    assert [m["id"] for m in search.upcoming_matches(FROM, TO, f"{DAY}T08:00")] == [drive_id]
    assert roads.calls == []


def test_the_search_answers_without_the_drives_far_by_road(isolated_db, fake_transit, monkeypatch):
    _drive(OTHER_SIDE, "08:00", "Other side")
    valley = _drive(VALLEY, "08:10", "Valley")
    _a_mountain_between(monkeypatch)
    answer = match_routes.match_ride(match_routes.MatchRequest(
        origin={"name": "From", "lat": FROM[0], "lon": FROM[1]}, destination={"name": "To", "lat": TO[0], "lon": TO[1]},
        requested_time=f"{DAY}T08:00",
    ))
    [match] = answer["driver_matches"]
    assert match["id"] == valley and "_route" not in match
    # Nor is the drive left out proposed as a ride with public transport.
    assert answer["combined_matches"] == []


# --- How far by car a drop-off is from the destination (a drive's card) -----------
def test_the_shortest_road_from_where_the_car_can_leave_its_route(monkeypatch):
    # 27 km from the closest point, by the next exit; 7 km and 9 minutes from 2 km before.
    Roads(monkeypatch, lambda lat, lon: 27.0 if lat > 46.49 else 7.0 if lat > 46.47 else 9.0)
    point = {"lat": 46.5, "lon": 7.0}
    assert road_gaps.shortest_roads([(ROUTE, point, 0.0)], OWN) == [(7.0, 7.0)]


def test_the_car_does_not_leave_its_route_before_the_pickup(monkeypatch):
    roads = Roads(monkeypatch, lambda lat, lon: 27.0 if lat > 46.49 else 7.0)
    point = {"lat": 46.5, "lon": 7.0}
    # Picked up 3 km before the drop-off: measured from the drop-off, 2 km before, and the pickup.
    pickup_km = matching.nearest_on_route(ROUTE, (46.5, 7.0))["route_km"] - 3.0
    assert road_gaps.shortest_roads([(ROUTE, point, pickup_km)], OWN) == [(7.0, 7.0)]
    [(sources, _)] = roads.calls
    assert [round(lat, 3) for lat, _ in sources] == [46.5, 46.482, 46.473]
    # Picked up 1 km before it: the next exit is the passenger's only way.
    assert road_gaps.shortest_roads([(ROUTE, point, pickup_km + 2.0)], OWN) == [(27.0, 27.0)]


def test_shortest_roads_asks_about_a_place_once_and_16_a_call(monkeypatch):
    roads = Roads(monkeypatch, lambda lat, lon: 12.0)
    places = [(ROUTE, {"lat": 46.2 + (i % 20) / 100.0, "lon": 7.0}, 0.0) for i in range(60)]
    assert road_gaps.shortest_roads(places, OWN) == [(12.0, 12.0)] * 60
    assert [len(sources) // len(road_gaps.BACK_KM) for sources, _ in roads.calls] == [16, 4]


def test_shortest_roads_without_a_route_a_road_or_an_answer(monkeypatch):
    roads = Roads(monkeypatch, lambda lat, lon: 12.0 if lat < 46.6 else "none")
    places = [(None, {"lat": 46.5, "lon": 7.0}, 0.0), (ROUTE, {"lat": 46.8, "lon": 7.0}, 0.0)]
    # No route: from the point alone. No road from any of a place's points: None for it.
    assert road_gaps.shortest_roads(places, OWN) == [(12.0, 12.0), None]
    assert len(roads.calls[0][0]) == 1 + len(road_gaps.BACK_KM)
    Roads(monkeypatch, lambda lat, lon: None)
    assert road_gaps.shortest_roads(places, OWN) is None
