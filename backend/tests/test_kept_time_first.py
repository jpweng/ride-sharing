"""
A search gives first the trips that keep the time asked for
(search.kept_time_first, docs/search-limits.md): a drive that leaves before
a time to leave at comes after those that don't, and so does a ride with
public transport that ends after a time to arrive by. Which trips are found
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


def test_the_order_within_each_group_stays():
    trips = [{"id": i, "pickup": {"time": f"{DAY}T{at}"}, "dropoff": {"time": f"{DAY}T10:00"}}
             for i, at in enumerate(["07:55", "08:40", "07:35", "08:05", "07:15", "08:00"])]
    first = search.kept_time_first(trips, f"{DAY}T08:00", "depart")
    assert [t["id"] for t in first] == [1, 3, 5, 0, 2, 4]
    assert trips[0]["id"] == 0  # a new list: the one given is as it was
    assert search.kept_time_first([], f"{DAY}T08:00", "depart") == []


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
    assert [m["pickup"]["time"][-5:] for m in found] == ["08:00", "07:56", "08:30", "07:53", "07:33"]
    # The same drives as before, in the order of merit within each group:
    # the closest in time first.
    by_merit = sorted(found, key=matching.merit)
    assert [m["pickup"]["time"][-5:] for m in by_merit] == ["08:00", "07:56", "07:53", "07:33", "08:30"]
    assert {m["id"] for m in found} == set(ids.values())
    # The time asked for is still said on each: only the order is new.
    assert [m["time_diff_min"] for m in found] == [0, -4, 30, -7, -27]


def test_to_arrive_by_a_time_every_drive_keeps_it(isolated_db):
    # A drive is only found when it drops off by the time: nothing to put after.
    for leaves in ("07:00", "07:27", "07:57"):
        _drive(leaves, f"Driver {leaves}")
    found = search.matches_for_search(PASSENGER_START, PASSENGER_END, f"{DAY}T10:00", "arrive")
    assert [m["dropoff"]["time"][-5:] for m in found] == ["09:20", "08:50", "08:23"]  # the latest arrival in time first
    assert found == sorted(found, key=matching.merit)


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
