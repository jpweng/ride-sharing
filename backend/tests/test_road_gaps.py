"""
Near by road, not only as the crow flies (road_gaps.py): which drives stay,
what is asked of the routing server, and what a search and its combined
trips do with it. Offline: the routing server's table is faked.
"""
from datetime import date, timedelta

import matching
import road_gaps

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
