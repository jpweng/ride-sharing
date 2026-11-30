"""
A ride for part of the way and public transport for the rest (combined.py):
where the passenger gets in and out of the car, which trips are proposed,
and the search's answer. Isolated database, offline: the timetable is faked.
"""
import re
from datetime import date, timedelta
from pathlib import Path

import combined
import database as db
import matching
import pytest
from api import LatLon
from routes import match as match_routes

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
DAY = (date.today() + timedelta(days=2)).isoformat()

# A drive due north along longitude 7.0: A (46.0) to B (46.9), 100 km in 100
# minutes, leaving at 08:00. One degree of latitude is about 111 km.
A, B = (46.0, 7.0), (46.9, 7.0)
DRIVE = {
    "id": 1, "driver_name": "Driver", "seats_available": 3, "departure_time": f"{DAY}T08:00",
    "origin_lat": A[0], "origin_lon": A[1], "destination_lat": B[0], "destination_lon": B[1],
    "route_distance_m": 100_000, "route_duration_s": 6000,
}
ROUTE = matching.prepare_route(None, DRIVE)  # two points: the straight line
NEAR_A = (46.05, 7.0)       # 5.6 km up the route
FAR_NORTH = (47.8, 7.0)     # 100 km beyond B
FAR_SOUTH = (45.2, 7.0)     # 89 km before A
NEAR_B = (46.85, 7.0)


def test_ride_first_gets_out_where_the_route_is_closest_to_the_destination():
    part = combined.car_part(DRIVE, ROUTE, NEAR_A, FAR_NORTH, combined.RIDE_FIRST)
    assert part["pickup"]["gap_km"] < 0.1 and part["pickup"]["time"].strftime("%H:%M") == "08:05"
    assert (round(part["dropoff"]["lat"], 2), part["dropoff"]["time"].strftime("%H:%M")) == (46.9, "09:40")
    assert 99 < part["far_gap_km"] < 101 and 93 < part["ride_km"] < 96


def test_transit_first_gets_in_where_the_route_is_closest_to_the_start():
    part = combined.car_part(DRIVE, ROUTE, FAR_SOUTH, NEAR_B, combined.TRANSIT_FIRST)
    assert (round(part["pickup"]["lat"], 2), part["pickup"]["time"].strftime("%H:%M")) == (46.0, "08:00")
    assert part["dropoff"]["gap_km"] < 0.1 and 88 < part["far_gap_km"] < 90


@pytest.mark.parametrize("origin, destination, shape", [
    (NEAR_A, NEAR_B, combined.RIDE_FIRST),         # near both ends: a plain match
    (NEAR_A, NEAR_B, combined.TRANSIT_FIRST),
    (NEAR_B, FAR_SOUTH, combined.RIDE_FIRST),      # the drive goes the other way
    (FAR_NORTH, NEAR_A, combined.TRANSIT_FIRST),
    ((46.05, 7.4), FAR_NORTH, combined.RIDE_FIRST),  # 30 km beside the route: too far to get in
])
def test_no_car_part(origin, destination, shape):
    assert combined.car_part(DRIVE, ROUTE, origin, destination, shape) is None


def test_a_ride_lasts_at_least_ten_minutes():
    # 12 km of a 290 km trip in 12 minutes: a ride, however long the trip.
    far = (48.6, 7.0)
    short = {**DRIVE, "destination_lat": 46.11, "route_distance_m": 12_000, "route_duration_s": 720}
    part = combined.car_part(short, matching.prepare_route(None, short), A, far, combined.RIDE_FIRST)
    assert 12 < part["ride_km"] < 12.5 and part["dropoff"]["time"].strftime("%H:%M") == "08:12"
    assert combined._could_make(short, A, far, combined.RIDE_FIRST, 10.0) is True
    # The same 12 km in 9 minutes: not worth a change.
    quick = {**short, "route_duration_s": 540}
    assert combined.car_part(quick, matching.prepare_route(None, quick), A, far, combined.RIDE_FIRST) is None
    assert combined._could_make(quick, A, far, combined.RIDE_FIRST, 10.0) is False
    # A drive that doesn't pass near the passenger's start isn't one for a ride first.
    assert combined._could_make(DRIVE, FAR_SOUTH, FAR_NORTH, combined.RIDE_FIRST, 10.0) is False


def test_a_ride_goes_the_passengers_way():
    # 60 km round a bend, east then north-west: the passenger ends 8 km closer to a
    # destination due north. Less than half of the km ridden: not their way.
    bend = {**DRIVE, "route_distance_m": 60_000, "route_duration_s": 3600}
    route = matching.prepare_route([[7.0, 46.0], [7.38, 46.0], [7.0, 46.07]], bend)
    assert combined.car_part(bend, route, A, FAR_NORTH, combined.RIDE_FIRST) is None
    # Straight north for the same time: it is.
    assert combined.car_part(DRIVE, ROUTE, A, FAR_NORTH, combined.RIDE_FIRST) is not None


# --- The search's answer ----------------------------------------------------------
START = LatLon(name="Start", lat=NEAR_A[0], lon=NEAR_A[1])
END = LatLon(name="End", lat=FAR_NORTH[0], lon=FAR_NORTH[1])


def _the_drive(at="08:00", name="Driver", duration_s=6000):
    return db.create_drive(
        driver_name=name, origin_name="A", origin_lat=A[0], origin_lon=A[1],
        destination_name="B", destination_lat=B[0], destination_lon=B[1],
        departure_time=f"{DAY}T{at}", seats_available=3, route_geometry=[[A[1], A[0]], [B[1], B[0]]],
        route_distance_m=100_000, route_duration_s=duration_s, route_source="osrm",
    )


def _connection(leaves, arrives):
    return {"departure": f"{DAY}T{leaves}:00+0100", "arrival": f"{DAY}T{arrives}:00+0100", "duration": None,
            "transfers": 0, "products": ["IC"], "legs": [], "operators": [], "booking_url": None}


@pytest.fixture
def network(isolated_db, fake_transit, monkeypatch):
    # No routing server: how far the car passes by road isn't known (road_gaps.py).
    monkeypatch.setattr(matching, "osrm_table", lambda sources, target: None)
    fake_transit.add_station("B, station", B[0], B[1])
    fake_transit.add_station("End, station", END.lat, END.lon)
    fake_transit.add_station("Start, station", START.lat, START.lon)
    fake_transit.set_connections("B, station", "End, station", [_connection("10:00", "11:00"), _connection("10:30", "11:30")])
    return fake_transit


def test_a_ride_then_public_transport(network):
    drive_id = _the_drive()
    [trip] = combined.find(START, END, f"{DAY}T08:00")
    assert (trip["id"], trip["shape"]) == (drive_id, combined.RIDE_FIRST)
    assert (trip["pickup"]["time"][-5:], trip["dropoff"]["time"][-5:]) == ("08:05", "09:40")
    # The first connection that leaves the stop 10 minutes or more after the car.
    assert trip["transit"]["connection"]["departure"][11:16] == "10:00"
    assert (trip["transit"]["from_station"], trip["transit"]["to_station"]) == ("B, station", "End, station")
    assert trip["change"]["name"] == trip["dropoff"]["name"] == "B, station"
    assert (trip["starts"][-5:], trip["arrives"][-5:], trip["total_min"]) == ("08:05", "11:00", 175)
    assert trip["transit"]["fare"]["full_chf"] > 0


def test_public_transport_then_a_ride(network):
    _the_drive()
    start, end = LatLon(name="Far", lat=FAR_SOUTH[0], lon=FAR_SOUTH[1]), LatLon(name="Near B", lat=NEAR_B[0], lon=NEAR_B[1])
    network.add_station("Far, station", start.lat, start.lon)
    network.add_station("A, station", A[0], A[1])
    network.set_connections("Far, station", "A, station", [_connection("06:10", "07:20"), _connection("06:40", "07:45")])
    [trip] = combined.find(start, end, f"{DAY}T06:30")
    assert trip["shape"] == combined.TRANSIT_FIRST
    # The last connection that is there 10 minutes before the car leaves (08:00).
    assert trip["transit"]["connection"]["departure"][11:16] == "06:40"
    # One lookup, from the time asked for (a trip may start 15 minutes before it).
    assert [q[2:] for q in network.connection_queries] == [(f"{DAY}T06:15", False)]
    assert (trip["starts"][-5:], trip["arrives"][-5:]) == ("06:40", trip["dropoff"]["time"][-5:])
    assert trip["change"]["name"] == trip["pickup"]["name"] == "A, station"


def test_leave_at_does_not_propose_leaving_long_before(network):
    _the_drive()
    assert len(combined.find(START, END, f"{DAY}T08:15")) == 1   # the car is there 10 minutes before
    assert combined.find(START, END, f"{DAY}T09:00") == []      # nearly an hour before: not what was asked


def test_arrive_by_is_about_the_end_of_the_whole_trip(network):
    _the_drive()
    assert len(combined.find(START, END, f"{DAY}T11:15", "arrive")) == 1
    assert combined.find(START, END, f"{DAY}T10:45", "arrive") == []  # public transport gets there at 11:00


def test_arrive_by_takes_the_drive_that_fits_a_connection_in_time(network):
    # The last bus that is there by 11:00 leaves at 08:00; the next arrives at 12:30.
    network.set_connections("B, station", "End, station", [_connection("08:00", "09:00"), _connection("11:30", "12:30")])
    in_time = _the_drive("06:00")                      # at the stop at 07:40
    for at in ("07:00", "07:15", "07:30"):             # closer to 11:00 by the estimate, too late for the bus
        _the_drive(at)
    [trip] = combined.find(START, END, f"{DAY}T11:00", "arrive")
    assert (trip["id"], trip["starts"][-5:], trip["arrives"][-5:]) == (in_time, "06:05", "09:00")
    # One lookup for all the drives that change there: the connections that arrive by the time asked for.
    assert network.connection_queries == [("B, station", "End, station", f"{DAY}T11:00", True)]


def test_arrive_by_a_drive_long_before_those_connections_gets_its_own_lookup(network):
    drive_id = _the_drive("06:00")
    network.set_connections("B, station", "End, station", lambda when: (
        [_connection("09:45", "10:45")] if when.endswith("T11:00") else [_connection("08:00", "09:00")]
    ))
    [trip] = combined.find(START, END, f"{DAY}T11:00", "arrive")
    assert (trip["id"], trip["arrives"][-5:]) == (drive_id, "09:00")
    assert [q[2:] for q in network.connection_queries] == [(f"{DAY}T11:00", True), (f"{DAY}T07:50", False)]


def test_leave_at_a_drive_long_after_the_first_connections_gets_its_own_lookup(network):
    _the_drive("10:00")
    start, end = LatLon(name="Far", lat=FAR_SOUTH[0], lon=FAR_SOUTH[1]), LatLon(name="Near B", lat=NEAR_B[0], lon=NEAR_B[1])
    network.add_station("Far, station", start.lat, start.lon)
    network.add_station("A, station", A[0], A[1])
    network.set_connections("Far, station", "A, station", lambda when: (
        [_connection("06:40", "07:45")] if when.endswith("T06:15") else [_connection("08:30", "09:40")]
    ))
    [trip] = combined.find(start, end, f"{DAY}T06:30")
    assert (trip["shape"], trip["starts"][-5:]) == (combined.TRANSIT_FIRST, "08:30")
    assert [q[2:] for q in network.connection_queries] == [(f"{DAY}T06:15", False), (f"{DAY}T09:50", True)]


def test_routes_are_loaded_for_the_drives_closest_to_when_the_passenger_is_there(network, monkeypatch):
    # To arrive by 11:00 after 195 km, a ride first leaves around 07:45, not around 11:00.
    monkeypatch.setattr(combined, "MAX_ROUTES_LOADED", 1)
    network.set_connections("B, station", "End, station", [_connection("08:00", "09:00")])
    _the_drive("10:30")
    _the_drive("11:00")
    in_time = _the_drive("06:00")
    [trip] = combined.find(START, END, f"{DAY}T11:00", "arrive")
    assert trip["id"] == in_time
    assert combined._away_min(DRIVE, combined.RIDE_FIRST, combined._naive(f"{DAY}T08:30"), "depart", 195.0) == 0
    assert combined._away_min(DRIVE, combined.TRANSIT_FIRST, combined._naive(f"{DAY}T06:30"), "depart", 60.0) == 30


def test_demo_drives_on_the_same_trip_count_as_one_route():
    demo = {**DRIVE, "is_demo": 1}
    assert combined._route_key(demo) == combined._route_key({**demo, "id": 2, "departure_time": f"{DAY}T09:00"})
    assert combined._route_key(DRIVE) != combined._route_key({**DRIVE, "id": 2})


def test_the_change_counts_in_minutes_as_the_times_are_shown(network):
    # The car is at the stop at 09:40:30, shown as 09:40: the 09:50 leaves 10 minutes later.
    _the_drive(duration_s=6030)
    network.set_connections("B, station", "End, station", [_connection("09:50", "10:50")])
    [trip] = combined.find(START, END, f"{DAY}T08:00")
    assert (trip["dropoff"]["time"][-5:], trip["transit"]["connection"]["departure"][11:16]) == ("09:40", "09:50")


def test_without_a_connection_that_fits_there_is_no_trip(network):
    _the_drive()
    network.set_connections("B, station", "End, station", [_connection("12:30", "13:30")])  # nearly three hours' wait
    assert combined.find(START, END, f"{DAY}T08:00") == []
    network.set_connections("B, station", "End, station", [])
    assert combined.find(START, END, f"{DAY}T08:00") == []


def test_much_slower_than_public_transport_alone_is_left_out(network):
    _the_drive()
    alone = {"connections": [_connection("08:10", "09:40")]}   # 90 minutes; the combined trip takes 175
    assert combined.find(START, END, f"{DAY}T08:00", transit_option=alone) == []
    as_quick = {"connections": [_connection("08:10", "10:55")]}
    [trip] = combined.find(START, END, f"{DAY}T08:00", transit_option=as_quick)
    assert trip["vs_transit_min"] == 10
    assert "transit_alone_fare" not in trip  # no fare known for public transport alone


def test_a_trip_says_what_the_train_alone_costs(network):
    _the_drive()
    fare = {"full_chf": 42.0, "half_chf": 21.0, "approximate": True}
    alone = {"connections": [_connection("08:10", "10:55")], "fare": fare}
    [trip] = combined.find(START, END, f"{DAY}T08:00", transit_option=alone)
    assert trip["transit_alone_fare"] == fare
    # Without public transport alone, there is nothing to compare with.
    [trip] = combined.find(START, END, f"{DAY}T08:00")
    assert "vs_transit_min" not in trip and "transit_alone_fare" not in trip


def test_two_drives_at_the_same_time_make_one_proposal(network):
    _the_drive(name="One")
    _the_drive(name="Two")
    assert len(combined.find(START, END, f"{DAY}T08:00")) == 1


def test_a_timetable_that_fails_means_no_combined_trips(network, monkeypatch):
    _the_drive()

    def down(*args, **kwargs):
        raise RuntimeError("down")

    monkeypatch.setattr(combined.transit, "get_connections", down)
    assert combined.find(START, END, f"{DAY}T08:00") == []


def test_the_search_answers_with_combined_trips(network, force_haversine):
    drive_id = _the_drive()
    answer = match_routes.match_ride(match_routes.MatchRequest(
        origin=START.model_dump(), destination=END.model_dump(), requested_time=f"{DAY}T08:00",
    ))
    assert answer["driver_matches"] == []
    [trip] = answer["combined_matches"]
    assert trip["id"] == drive_id and trip["bookable"] is True
    assert trip["price_chf"] is not None           # the car's part, as for a match
    assert trip["driver_name"] is None              # not signed in: who drives isn't said


def test_next_to_enough_drives_for_the_whole_way_demo_drives_are_left_out(network):
    demo = db.create_drive(
        driver_name="Demo", origin_name="A", origin_lat=A[0], origin_lon=A[1],
        destination_name="B", destination_lat=B[0], destination_lon=B[1],
        departure_time=f"{DAY}T08:00", seats_available=3, route_geometry=[[A[1], A[0]], [B[1], B[0]]],
        route_distance_m=100_000, route_duration_s=6000, route_source="osrm", is_demo=True,
    )
    # Three drives found for the whole trip: the demo drive's part of the way is proposed too.
    assert [t["id"] for t in combined.find(START, END, f"{DAY}T08:00", exclude_ids={101, 102, 103})] == [demo]
    network.connection_queries.clear()
    # Four: it isn't, and the timetable isn't asked.
    assert combined.find(START, END, f"{DAY}T08:00", exclude_ids={101, 102, 103, 104}) == []
    assert network.connection_queries == []
    # A drive that can be booked still is.
    real = _the_drive("08:15")
    assert [t["id"] for t in combined.find(START, END, f"{DAY}T08:00", exclude_ids={101, 102, 103, 104})] == [real]


def test_public_transport_alone_can_be_given_as_it_arrives(network):
    _the_drive()
    asked = []

    def alone():
        asked.append(len(network.connection_queries))
        return {"connections": [_connection("08:10", "10:55")]}

    [trip] = combined.find(START, END, f"{DAY}T08:00", transit_option=alone)
    assert trip["vs_transit_min"] == 10
    assert asked == [1]   # once, after the trip's own connection was looked up


def test_the_search_asks_the_timetable_side_by_side(network, force_haversine, monkeypatch):
    import threading
    _the_drive()
    started = threading.Event()
    find = combined.find

    def find_and_say_so(*args, **kwargs):
        started.set()
        return find(*args, **kwargs)

    # Public transport alone answers only once the combined trips are being looked for.
    monkeypatch.setattr(match_routes.combined, "find", find_and_say_so)
    monkeypatch.setattr(match_routes.transit, "transit_option_for_trip", lambda *a, **k: (
        {"from_station": "Start, station", "to_station": "End, station", "fare": None,
         "connections": [_connection("08:10", "10:55")]} if started.wait(5) else None
    ))
    answer = match_routes.match_ride(match_routes.MatchRequest(
        origin=START.model_dump(), destination=END.model_dump(), requested_time=f"{DAY}T08:00",
    ))
    assert answer["transit_option"]["to_station"] == "End, station"
    assert [trip["vs_transit_min"] for trip in answer["combined_matches"]] == [10]


# --- A ride between two public transport legs -----------------------------------------
# The drive A -> B is near neither end of a trip from 89 km south of A to 100 km north of B.
SOUTH = LatLon(name="Far", lat=FAR_SOUTH[0], lon=FAR_SOUTH[1])


@pytest.fixture
def both_ends(network):
    network.add_station("Far, station", SOUTH.lat, SOUTH.lon)
    network.add_station("A, station", A[0], A[1])
    network.set_connections("Far, station", "A, station", [_connection("06:10", "07:20"), _connection("06:40", "07:45")])
    return network


def test_a_ride_between_two_public_transport_legs(both_ends):
    drive_id = _the_drive()
    [trip] = combined.find(SOUTH, END, f"{DAY}T06:30")
    assert (trip["id"], trip["shape"]) == (drive_id, combined.TRANSIT_BOTH)
    # The whole drive, from the stop where it starts to the stop where it ends.
    assert (trip["pickup"]["name"], trip["pickup"]["time"][-5:]) == ("A, station", "08:00")
    assert (trip["dropoff"]["name"], trip["dropoff"]["time"][-5:]) == ("B, station", "09:40")
    assert (trip["change_before"]["name"], trip["change_after"]["name"]) == ("A, station", "B, station")
    assert 99 < trip["ride_km"] < 101 and len(trip["route_geometry"]) == 2
    before, after = trip["transit_before"], trip["transit_after"]
    assert (before["from_station"], before["to_station"], before["connection"]["departure"][11:16]) == ("Far, station", "A, station", "06:40")
    assert (after["from_station"], after["to_station"], after["connection"]["departure"][11:16]) == ("B, station", "End, station", "10:00")
    assert before["fare"]["full_chf"] > 0 and after["fare"]["full_chf"] > 0
    assert "transit" not in trip and "change" not in trip
    assert (trip["starts"][-5:], trip["arrives"][-5:], trip["total_min"]) == ("06:40", "11:00", 260)
    # The leg at the end the time is about with one lookup from that time, the other at the car's.
    assert [q[2:] for q in both_ends.connection_queries] == [(f"{DAY}T06:15", False), (f"{DAY}T09:50", False)]


def test_a_ride_between_to_arrive_by_a_time(both_ends):
    _the_drive()
    [trip] = combined.find(SOUTH, END, f"{DAY}T11:15", "arrive")
    assert (trip["shape"], trip["starts"][-5:], trip["arrives"][-5:]) == (combined.TRANSIT_BOTH, "06:40", "11:00")
    assert [q[2:] for q in both_ends.connection_queries] == [(f"{DAY}T11:15", True), (f"{DAY}T07:50", True)]
    assert combined.find(SOUTH, END, f"{DAY}T10:45", "arrive") == []  # the bus gets there at 11:00


def test_rides_between_fill_what_a_search_has_room_for(both_ends):
    _the_drive()
    # Four drives already found for the whole trip: nothing to add.
    assert combined.find(SOUTH, END, f"{DAY}T06:30", exclude_ids={101, 102, 103, 104}) == []
    assert len(combined.find(SOUTH, END, f"{DAY}T06:30", exclude_ids={101, 102, 103})) == 1


def test_a_ride_between_may_take_longer_than_the_others_but_not_any_longer(both_ends):
    _the_drive()
    # 260 minutes. Public transport alone in 160: within 1.5 times plus 30. In 150: not.
    [trip] = combined.find(SOUTH, END, f"{DAY}T06:30", transit_option={"connections": [_connection("06:30", "09:10")]})
    assert trip["vs_transit_min"] == 100
    assert combined.find(SOUTH, END, f"{DAY}T06:30", transit_option={"connections": [_connection("06:30", "09:00")]}) == []


def test_a_ride_between_goes_the_passengers_way(both_ends):
    _the_drive()
    # From 92 km east of A, the way by A and B is a third longer than the straight line.
    aside = LatLon(name="Aside", lat=46.0, lon=8.2)
    both_ends.add_station("Aside, station", aside.lat, aside.lon)
    both_ends.set_connections("Aside, station", "A, station", [_connection("06:40", "07:45")])
    assert combined.find(aside, END, f"{DAY}T06:30") == []
    # The other way round, the drive takes them away from where they are going.
    both_ends.add_station("B, station", B[0], B[1])
    both_ends.set_connections("End, station", "B, station", [_connection("06:40", "07:45")])
    both_ends.set_connections("A, station", "Far, station", [_connection("10:00", "11:00")])
    assert combined.find(END, SOUTH, f"{DAY}T06:30") == []
    assert combined._between_candidates((END.lat, END.lon), FAR_SOUTH, combined._naive(f"{DAY}T06:30"), "depart", 240, 10.0, set()) == []


def test_a_drive_near_one_end_is_not_a_ride_between(network):
    drive_id = _the_drive()
    assert [c["shape"] for c in combined._candidates(NEAR_A, FAR_NORTH, combined._naive(f"{DAY}T08:00"), "depart", 240, 10.0, set())] == [combined.RIDE_FIRST]
    assert combined._between_candidates(NEAR_A, FAR_NORTH, combined._naive(f"{DAY}T08:00"), "depart", 240, 10.0, set()) == []
    # And one already proposed isn't proposed again.
    [trip] = combined.find(START, END, f"{DAY}T08:00")
    assert (trip["id"], trip["shape"]) == (drive_id, combined.RIDE_FIRST)


def test_the_search_answers_with_a_ride_between(both_ends, force_haversine):
    _the_drive()
    answer = match_routes.match_ride(match_routes.MatchRequest(
        origin=SOUTH.model_dump(), destination=END.model_dump(), requested_time=f"{DAY}T06:30",
    ))
    [trip] = answer["combined_matches"]
    assert trip["shape"] == combined.TRANSIT_BOTH and trip["bookable"] is True
    assert trip["price_chf"] is not None and trip["driver_name"] is None


# --- The walk between the passenger's own end of the trip and the car's ------------
# 1.3 km east of the route: 20 minutes on foot (1.3 times the straight line, at 12 minutes a km).
OFF_START = LatLon(name="Start", lat=NEAR_A[0], lon=NEAR_A[1] + 0.0168)
OFF_END = LatLon(name="Near B", lat=NEAR_B[0], lon=NEAR_B[1] + 0.0171)


def test_a_ride_first_starts_when_the_passenger_leaves_for_the_pickup(network):
    _the_drive()
    [trip] = combined.find(OFF_START, END, f"{DAY}T08:00")
    assert (trip["pickup"]["gap_km"], trip["pickup"]["walk_min"]) == (1.3, 20)
    # The trip starts when they leave their start, 20 minutes before the car is at the pickup.
    assert (trip["pickup"]["time"][-5:], trip["starts"][-5:]) == ("08:05", "07:45")
    assert (trip["arrives"][-5:], trip["total_min"]) == ("11:00", 195)
    # The car and the connection are as without the walk: 20 minutes to change.
    assert (trip["dropoff"]["time"][-5:], trip["transit"]["connection"]["departure"][11:16]) == ("09:40", "10:00")
    assert trip["dropoff"]["walk_min"] is None
    # The time asked for is still about what they board: the car, at 08:05:33.
    assert trip["time_diff_min"] == 6


def test_at_the_pickup_the_trip_starts_with_the_car(network):
    _the_drive()
    [trip] = combined.find(START, END, f"{DAY}T08:00")
    assert trip["pickup"]["walk_min"] is None
    assert (trip["starts"][-5:], trip["total_min"]) == (trip["pickup"]["time"][-5:], 175)


def test_a_ride_last_ends_when_the_passenger_is_at_their_destination(network):
    _the_drive()
    start = LatLon(name="Far", lat=FAR_SOUTH[0], lon=FAR_SOUTH[1])
    network.add_station("Far, station", start.lat, start.lon)
    network.add_station("A, station", A[0], A[1])
    network.set_connections("Far, station", "A, station", [_connection("06:40", "07:45")])
    [trip] = combined.find(start, OFF_END, f"{DAY}T06:30")
    assert (trip["shape"], trip["dropoff"]["gap_km"], trip["dropoff"]["walk_min"]) == (combined.TRANSIT_FIRST, 1.3, 20)
    assert (trip["starts"][-5:], trip["dropoff"]["time"][-5:], trip["arrives"][-5:]) == ("06:40", "09:34", "09:54")
    assert trip["total_min"] == 194 and trip["pickup"]["walk_min"] is None


def test_the_walk_does_not_decide_which_trips_are_proposed(network):
    _the_drive()
    # To leave at 08:05 the passenger leaves at 07:45, more than 15 minutes
    # before: the car is at the pickup at the time asked for, and that counts.
    [trip] = combined.find(OFF_START, END, f"{DAY}T08:05")
    assert (trip["starts"][-5:], trip["pickup"]["time"][-5:], trip["time_diff_min"]) == ("07:45", "08:05", 1)
    # Nor what is much slower than public transport alone (175 minutes in what
    # they ride, as much as 1.25 times 128 plus 15): but what the trip says
    # about public transport alone is about all of it, the walk included.
    alone = {"connections": [_connection("08:10", "10:18")]}
    [trip] = combined.find(OFF_START, END, f"{DAY}T08:00", transit_option=alone)
    assert (trip["total_min"], trip["vs_transit_min"]) == (195, 67)
    [same] = combined.find(START, END, f"{DAY}T08:00", transit_option=alone)
    assert (same["total_min"], same["vs_transit_min"]) == (175, 47)


def test_too_far_to_walk_the_trip_is_counted_from_the_car(network):
    # 5 km from the route: 78 minutes on foot, which nobody walks to a car.
    far_off = LatLon(name="Start", lat=NEAR_A[0], lon=NEAR_A[1] + 0.0647)
    _the_drive()
    [trip] = combined.find(far_off, END, f"{DAY}T08:00")
    assert (trip["pickup"]["gap_km"], trip["pickup"]["walk_min"]) == (5.0, None)
    assert (trip["starts"][-5:], trip["total_min"]) == (trip["pickup"]["time"][-5:], 175)


def _roads(monkeypatch, km):
    """The routing server's answer: `km` of road from the car's route to the passenger's place."""
    asked = []

    def table(sources, target):
        asked.append(target)
        return [(km * 1000.0, km * 60.0)] * len(sources)
    monkeypatch.setattr(matching, "osrm_table", table)
    return asked


def test_a_ride_last_ends_near_the_destination_by_road_too(network, monkeypatch):
    # The car drops the passenger 1.3 km from their destination, and 39 km of
    # road from it (a mountain between the two): no way to end a trip.
    _the_drive()
    start = LatLon(name="Far", lat=FAR_SOUTH[0], lon=FAR_SOUTH[1])
    network.add_station("Far, station", start.lat, start.lon)
    network.add_station("A, station", A[0], A[1])
    network.set_connections("Far, station", "A, station", [_connection("06:40", "07:45")])
    asked = _roads(monkeypatch, 39.0)
    assert combined.find(start, OFF_END, f"{DAY}T06:30") == []
    # Asked of the routing server about their destination, before the timetable is asked anything.
    assert asked == [(OFF_END.lat, OFF_END.lon)] and network.connection_queries == []
    # Up to 20 km of road (twice the 10 km a search looks around), the trip is proposed.
    _roads(monkeypatch, 20.0)
    [trip] = combined.find(start, OFF_END, f"{DAY}T06:30")
    assert (trip["shape"], trip["dropoff"]["gap_km"]) == (combined.TRANSIT_FIRST, 1.3)


def test_a_ride_first_starts_near_the_start_by_road_too(network, monkeypatch):
    _the_drive()
    asked = _roads(monkeypatch, 39.0)
    assert combined.find(OFF_START, END, f"{DAY}T08:00") == []
    assert asked == [(OFF_START.lat, OFF_START.lon)]
    # A car that passes at the passenger's start is there: nothing is asked.
    asked.clear()
    [trip] = combined.find(START, END, f"{DAY}T08:00")
    assert trip["shape"] == combined.RIDE_FIRST and asked == []


def test_a_ride_between_two_legs_has_no_walk_to_the_car(both_ends):
    _the_drive()
    # Public transport takes the passenger to the car and on from it, whatever the search's radius.
    [trip] = combined.find(SOUTH, END, f"{DAY}T06:30")
    assert trip["pickup"]["walk_min"] is None and trip["dropoff"]["walk_min"] is None
    assert (trip["starts"][-5:], trip["arrives"][-5:], trip["total_min"]) == ("06:40", "11:00", 260)


def test_the_card_shows_the_walk():
    script = (FRONTEND / "combined.js").read_text()
    app = (FRONTEND / "app.js").read_text()  # the walk's step and note, shared with a drive for the whole trip
    # A step of its own in the details, before the car of a ride first, after it for a ride last.
    assert '${walked === "pickup" ? walkStep("pickup", m.pickup, m.pickup.walk_min, m.starts, origin) : ""}${transitStep(before)}' in script
    assert '${transitStep(after)}${walked === "dropoff" ? walkStep("dropoff", m.dropoff, m.dropoff.walk_min, m.arrives, destination) : ""}' in script
    step = app[app.index("function walkStep(kind, point, minutes, ownTime, own) {"):app.index("function walkNote(kind, point, minutes) {")]
    # From when they leave to the car's time (or from the car's to when they are there).
    assert 'kind === "pickup" ? [ownTime, point.time] : [point.time, ownTime]' in step
    assert 't(kind === "pickup" ? "combined.walkToPickup" : "combined.walkFromDropoff")' in step
    assert 't("combined.walkAbout", { duration: fmtMinutes(minutes) })' in step and "directions-link" in step
    # On the card, beyond a short walk, instead of the distance alone.
    assert "${walked ? walkNote(walked, m[walked], m[walked].walk_min) : farGapsNote(carEnd)}" in script
    assert 'kind === "pickup" ? "combined.pickupWalk" : "combined.dropoffWalk"' in app


def test_the_page_shows_them():
    html = (FRONTEND / "index.html").read_text()
    scripts = re.findall(r'<script src="([^"]+)"', html)
    assert 'id="ride-combined"' in html and scripts.index("combined.js") > scripts.index("app.js")
    script = (FRONTEND / "combined.js").read_text()
    assert "RESULT_SECTIONS.push(" in script and 'cardExtras("combined", m, card)' in script
    # A card starts with the whole trip: its times, how long it takes, and the ride and the tickets together.
    assert "${tripLine(m.starts, m.arrives, m.total_min, combinedPrice(m, cost))}" in script
    price = script[script.index("function combinedCost(m, legs) {"):script.index("// The car's part of a combined trip on the map")]
    assert "t(`price.amount${approx}`, { price: fmtChf(m.price_chf + train) })" in price
    assert "t(`price.rideAndTrain${approx}`, { ride: fmtChf(m.price_chf), train: fmtChf(train) })" in price
    # A leg without a fare: no total, the ride's price "+ ticket", and that the ticket isn't included.
    assert 'tripPrice(t("price.amountPlusTicket", { price: fmtChf(m.price_chf) }), t("price.withoutTicket"))' in price
    # Under the amount: what the train alone costs for the whole trip, to compare.
    assert 't(alone.approximate ? "price.trainAloneApprox" : "price.trainAlone", { price: fmtChf(alone.full_chf) })' in price
    # Then how it goes, in order: who drives the passenger, public transport before or after.
    assert "${tripHow([part(before), drives, part(after)])}" in script
    assert "whoDrives(m, between ? { to: townOf(m.change_after.name) } : rideFirst ? { to: townOf(m.change.name) } : { on: true })" in script
    # The details give the steps once, with their times and what belongs to each: the seat's
    # price with the ride, the lines, the ticket and the link to it with a connection.
    card = script[script.index("card.innerHTML = `"):script.index('cardExtras("combined", m, card)')]
    details = card.index('<div class="match-details" hidden>')
    assert card.index("${tripLine(") < card.index("${tripHow(") < details < card.index('<div class="combined-steps">')
    assert "renderConnections(" not in script and "last-mile" not in script  # no second list of the connections
    assert 't("price.perSeat", { price: fmtChf(m.price_chf) })' in script
    assert "connectionLength(leg.connection)" in script and "connectionLines(leg.connection)" in script
    # A leg's ticket: its price, or that it is still loading (app.js: fareHtml), and the link to it.
    assert '<span class="leg-fare">${fareHtml(leg)}</span> ${ticketsLink(leg.connection)}' in script
    # A card says when the trip is quicker than public transport alone, never that it is longer.
    assert 't("combined.vsFaster"' in script and "vsSlower" not in script and "vsSame" not in script
    # A ride between two public transport legs: three steps, a fare and a connection for each leg.
    assert 't("combined.carBetween", { from: m.change_before.name, to: m.change_after.name })' in script
    assert "${transitStep(before)}${ride}${transitStep(after)}" in script and "legs.map((leg) =>" in script
    assert "m.ride_from = between ? m.change_before :" in script and "m.ride_to = between ? m.change_after :" in script
    # Asking for a seat is for the car's part: to or from the stop where the passenger changes.
    assert 'if (kind === "combined") Object.assign(body, { origin: item.ride_from, destination: item.ride_to });' in (FRONTEND / "bookings.js").read_text()
