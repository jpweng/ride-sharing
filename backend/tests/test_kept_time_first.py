"""
A search gives its trips in the order of their time, as a timetable does
(search.kept_time_first, docs/search-limits.md): first those that keep the
time asked for, the earliest first; then those that leave before a time to
leave at, the closest to it first. The same for a ride with public
transport, and mirrored for a time to arrive by. Which trips are found
doesn't change. Isolated database, offline.
"""
import re
from datetime import date, timedelta
from pathlib import Path

import pytest

import combined
import database as db
import matching
import search
from test_combined import END, START, _the_drive, network  # noqa: F401 (fixture)
from test_combined import DAY as COMBINED_DAY

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
DAY = (date.today() + timedelta(days=2)).isoformat()


@pytest.mark.parametrize("starts, arrives, asked, kind, kept", [
    ("08:00", "09:00", "08:00", "depart", True),
    ("08:40", "09:40", "08:00", "depart", True),    # later: what "leave at" asks for
    ("07:56", "08:56", "08:00", "depart", True),    # a few minutes are no difference
    ("07:55", "08:55", "08:00", "depart", False),   # from five on, its card says so
    ("06:10", "07:10", "08:00", "depart", False),
    ("07:00", "09:00", "09:00", "arrive", True),
    ("05:00", "06:00", "09:00", "arrive", True),    # earlier: what "arrive by" asks for
    ("07:00", "09:04", "09:00", "arrive", True),
    ("07:00", "09:05", "09:00", "arrive", False),
    ("09:30", "10:30", "09:00", "arrive", False),
])
def test_what_keeps_the_time_asked_for(starts, arrives, asked, kind, kept):
    assert search.keeps_asked_time(f"{DAY}T{starts}", f"{DAY}T{arrives}", f"{DAY}T{asked}", kind) is kept


def test_the_same_few_minutes_as_the_cards_note():
    # A card says "Leaves N min before the time you asked for" from MINUTE_STEP
    # minutes (asked_time.js): those cards are the ones that come after.
    step = int(re.search(r"^const MINUTE_STEP = (\d+);", (FRONTEND / "app.js").read_text(), re.M).group(1))
    assert search.ON_TIME_MIN == step
    assert "if (!(off >= MINUTE_STEP)) return \"\";" in (FRONTEND / "asked_time.js").read_text()
    # Rounded as the page rounds: 4 min 30 before is five, 4 min 29 is four.
    assert search.keeps_asked_time(f"{DAY}T07:55:30", f"{DAY}T09:00", f"{DAY}T08:00", "depart") is False
    assert search.keeps_asked_time(f"{DAY}T07:55:31", f"{DAY}T09:00", f"{DAY}T08:00", "depart") is True
    # A time with an offset is the same time.
    assert search.keeps_asked_time(f"{DAY}T07:50", f"{DAY}T09:00", f"{DAY}T08:00:00+01:00", "depart") is False


def _trips(*times):
    return [{"id": i, "pickup": {"time": f"{DAY}T{starts}"}, "dropoff": {"time": f"{DAY}T{arrives}"}}
            for i, (starts, arrives) in enumerate(times)]


def _order(trips, asked, kind="depart"):
    return [t["pickup"]["time"][-5:] for t in search.kept_time_first(trips, f"{DAY}T{asked}", kind)]


def test_to_leave_at_a_time_the_earliest_first_then_those_before_it():
    trips = _trips(*[(at, "10:00") for at in ("07:55", "08:40", "07:35", "08:05", "07:15", "08:00")])
    # From the time asked for onwards, as a timetable; then back from it.
    assert _order(trips, "08:00") == ["08:00", "08:05", "08:40", "07:55", "07:35", "07:15"]
    assert trips[0]["pickup"]["time"].endswith("07:55")  # a new list: the one given is as it was
    assert search.kept_time_first([], f"{DAY}T08:00", "depart") == []
    # A few minutes before is no difference: such a drive is in its place in time, the first.
    assert _order(_trips(("08:10", "09:00"), ("07:57", "08:50"), ("07:50", "08:40")), "08:00") == ["07:57", "08:10", "07:50"]


def test_to_arrive_by_a_time_the_latest_arrival_first_then_those_after_it():
    trips = _trips(("07:00", "08:20"), ("07:30", "08:58"), ("07:40", "09:10"), ("06:00", "07:10"), ("08:00", "09:40"))
    order = [t["dropoff"]["time"][-5:] for t in search.kept_time_first(trips, f"{DAY}T09:00", "arrive")]
    # The one to take first: the last that is there by 09:00. Then those that arrive after it, the closest first.
    assert order == ["08:58", "08:20", "07:10", "09:10", "09:40"]


def test_two_trips_at_the_same_time_stay_in_the_order_they_were_in():
    trips = _trips(("08:05", "09:00"), ("08:05", "08:50"), ("08:05", "09:10"))
    assert [t["id"] for t in search.kept_time_first(trips, f"{DAY}T08:00", "depart")] == [0, 1, 2]


# A drive due north, 100 km in 100 minutes: a passenger who gets in after a
# third of it (33 minutes after it leaves) and out after five sixths.
PASSENGER_START, PASSENGER_END = (46.3, 7.0), (46.75, 7.0)


def _drive(leaves, name):
    return db.create_drive(
        driver_name=name, origin_name="South", origin_lat=46.0, origin_lon=7.0,
        destination_name="North", destination_lat=46.9, destination_lon=7.0,
        departure_time=f"{DAY}T{leaves}", seats_available=3, route_geometry=[[7.0, 46.0], [7.0, 46.9]],
        route_distance_m=100_000, route_duration_s=6000, route_source="osrm",
    )


def test_a_search_gives_the_drives_that_keep_the_time_first(isolated_db):
    # Pickups at 07:33, 07:53, 07:56, 08:00 and 08:30, for a passenger who leaves at 08:00.
    ids = {pickup: _drive(leaves, f"Driver {pickup}") for leaves, pickup in
           [("07:00", "07:33"), ("07:20", "07:53"), ("07:23", "07:56"), ("07:27", "08:00"), ("07:57", "08:30")]}
    found = search.matches_for_search(PASSENGER_START, PASSENGER_END, f"{DAY}T08:00")
    # From 08:00 on in the order of their time (07:56 is no difference), then back from it.
    assert [m["pickup"]["time"][-5:] for m in found] == ["07:56", "08:00", "08:30", "07:53", "07:33"]
    # The same drives as by merit, which still decides which ones a search has.
    by_merit = sorted(found, key=matching.merit)
    assert [m["pickup"]["time"][-5:] for m in by_merit] == ["08:00", "07:56", "07:53", "07:33", "08:30"]
    assert {m["id"] for m in found} == set(ids.values())
    # The time asked for is still said on each: only the order is new.
    assert [m["time_diff_min"] for m in found] == [-4, 0, 30, -7, -27]


def test_to_arrive_by_a_time_every_drive_keeps_it(isolated_db):
    # A drive is only found when it drops off by the time: nothing to put after.
    for leaves in ("07:00", "07:27", "07:57"):
        _drive(leaves, f"Driver {leaves}")
    found = search.matches_for_search(PASSENGER_START, PASSENGER_END, f"{DAY}T10:00", "arrive")
    assert [m["dropoff"]["time"][-5:] for m in found] == ["09:20", "08:50", "08:23"]  # the latest arrival in time first


def test_a_ride_with_public_transport_that_leaves_before_the_time_comes_after(network):  # noqa: F811
    early = _the_drive(at="07:50")                 # picks up at 07:55, the train arrives at 11:00
    in_time = _the_drive(at="08:20", name="Other")  # picks up at 08:25, the train arrives at 11:30
    trips = combined.find(START, END, f"{COMBINED_DAY}T08:00")
    assert [(t["id"], t["starts"][-5:], t["arrives"][-5:]) for t in trips] == [
        (in_time, "08:25", "11:30"), (early, "07:55", "11:00"),
    ]
    # Asked for 07:55, both keep the time: the earliest arrival first, as before.
    trips = combined.find(START, END, f"{COMBINED_DAY}T07:55")
    assert [t["id"] for t in trips] == [early, in_time]
