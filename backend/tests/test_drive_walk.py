"""
A drive for the whole trip counts the walk to and from the car
(meeting_points.with_own_times, docs/passenger-page.md): a search gives
each drive the passenger's own "starts", "arrives" and "total_min", and
puts first the drives that keep the time asked for by those times.
Isolated database, offline.
"""
from datetime import date, timedelta

import pytest

import combined
import database as db
import meeting_points
from api import LatLon
from routes import match as match_routes

DAY = (date.today() + timedelta(days=2)).isoformat()


def _match(pickup_walk=None, dropoff_walk=None, pickup="16:15", dropoff="17:05"):
    onward = {"walk_min": dropoff_walk, "car_min": 2, "transit_min": None} if dropoff_walk else None
    return {"pickup": {"time": f"{DAY}T{pickup}", "walk_min": pickup_walk}, "dropoff": {"time": f"{DAY}T{dropoff}", "onward": onward}}


def _times(match):
    done = meeting_points.with_own_times(match)
    return done["starts"][-5:], done["arrives"][-5:], done["total_min"]


def test_the_walks_come_before_the_pickup_and_after_the_drop_off():
    assert _times(_match()) == ("16:15", "17:05", 50)                 # the car at both doors
    assert _times(_match(pickup_walk=20)) == ("15:55", "17:05", 70)
    assert _times(_match(dropoff_walk=8)) == ("16:15", "17:13", 58)
    assert _times(_match(pickup_walk=20, dropoff_walk=8)) == ("15:55", "17:13", 78)
    # Over midnight: the date goes with it.
    late = meeting_points.with_own_times(_match(dropoff_walk=30, pickup="23:00", dropoff="23:50"))
    assert late["arrives"] == f"{(date.fromisoformat(DAY) + timedelta(days=1)).isoformat()}T00:20"


def test_beyond_an_hour_on_foot_is_no_walk():
    # The trip is counted from the car at that end: the card says how far it is.
    assert meeting_points.MAX_WALK_MIN == combined.MAX_WALK_MIN == 60
    assert _times(_match(pickup_walk=60)) == ("15:15", "17:05", 110)
    assert _times(_match(pickup_walk=61)) == ("16:15", "17:05", 50)
    assert _times(_match(pickup_walk=140, dropoff_walk=75)) == ("16:15", "17:05", 50)
    assert [meeting_points.counted_walk(m) for m in (None, 0, 1, 60, 61)] == [0, 0, 1, 60, 0]


# A drive due north, 100 km in 100 minutes. A passenger whose start is on
# its way gets in after a third of it; one 1.3 km to the east of the road
# walks about 20 minutes to it.
ON_THE_ROAD, OFF_THE_ROAD, END = (46.3, 7.0), (46.3, 7.0169), (46.75, 7.0)


def _drive(leaves, name="Driver"):
    return db.create_drive(
        driver_name=name, origin_name="South", origin_lat=46.0, origin_lon=7.0,
        destination_name="North", destination_lat=46.9, destination_lon=7.0,
        departure_time=f"{DAY}T{leaves}", seats_available=3, route_geometry=[[7.0, 46.0], [7.0, 46.9]],
        route_distance_m=100_000, route_duration_s=6000, route_source="osrm",
    )


def _search(start, asked, kind="depart", end=END):
    return match_routes.match_ride(match_routes.MatchRequest(
        origin=LatLon(name="Start", lat=start[0], lon=start[1]), destination=LatLon(name="End", lat=end[0], lon=end[1]),
        requested_time=f"{DAY}T{asked}", time_kind=kind, drives_only=True,
    ))["driver_matches"]


@pytest.fixture
def offline(isolated_db, force_haversine, fake_transit):
    return fake_transit


def test_a_search_gives_each_drive_the_passengers_own_times(offline):
    _drive("07:27")  # at the passenger's latitude at 08:00
    [at_the_door] = _search(ON_THE_ROAD, "08:00")
    assert (at_the_door["pickup"]["time"][-5:], at_the_door["starts"][-5:], at_the_door["pickup"]["walk_min"]) == ("08:00", "08:00", None)
    assert at_the_door["arrives"] == at_the_door["dropoff"]["time"] and at_the_door["total_min"] == 50

    [a_walk_away] = _search(OFF_THE_ROAD, "08:00")
    pickup = a_walk_away["pickup"]
    assert (pickup["time"][-5:], pickup["gap_km"], pickup["walk_min"]) == ("08:00", 1.3, 20)
    # They leave 20 minutes before the car is there.
    assert (a_walk_away["starts"][-5:], a_walk_away["arrives"][-5:], a_walk_away["total_min"]) == ("07:40", "08:50", 70)


def test_the_drives_that_keep_the_time_do_by_the_passengers_own_times(offline):
    # Both cars pass at or after 08:00, the first one sooner: but the passenger walks 20 minutes to the road.
    sooner, later = _drive("07:29", "Sooner"), _drive("07:50", "Later")  # there at 08:02 and at 08:23
    found = _search(OFF_THE_ROAD, "08:00")
    assert [(m["id"], m["pickup"]["time"][-5:], m["starts"][-5:]) for m in found] == [
        (later, "08:23", "08:03"),     # leaving at 08:03: keeps the time asked for
        (sooner, "08:02", "07:42"),    # leaving at 07:42: before it, though the car isn't
    ]
    # On the road itself nobody walks: the sooner car first.
    assert [m["id"] for m in _search(ON_THE_ROAD, "08:00")] == [sooner, later]


def test_the_order_is_the_passengers_times_not_how_close_the_car_passes(offline):
    # By merit the 08:30 car comes last (half an hour off); in time it is
    # between the two others that keep the time asked for.
    for leaves, name in (("07:27", "At eight"), ("07:57", "Half past"), ("08:17", "Ten to nine"), ("07:07", "Twenty to")):
        _drive(leaves, name)
    assert [m["starts"][-5:] for m in _search(ON_THE_ROAD, "08:00")] == ["08:00", "08:30", "08:50", "07:40"]


def test_to_arrive_by_a_time_the_walk_from_the_drop_off_counts(offline):
    # Dropped off at 08:50 and at 08:29, 1.3 km to the west of the destination: about 20 minutes on foot.
    late, in_time = _drive("07:27", "Late"), _drive("07:06", "In time")
    far_end = (46.75, 7.0171)
    found = _search(ON_THE_ROAD, "09:00", "arrive", end=far_end)
    assert [(m["id"], m["dropoff"]["time"][-5:], m["arrives"][-5:]) for m in found] == [
        (in_time, "08:29", "08:49"),   # there by 09:00
        (late, "08:50", "09:10"),      # dropped off in time, there ten minutes after it
    ]
    assert all(m["dropoff"]["onward"]["walk_min"] == 20 for m in found)
