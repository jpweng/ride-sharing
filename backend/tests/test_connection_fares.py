"""
What a ticket costs for a public transport connection
(fares.fare_for_connection, docs/train-fares.md): the distance tariff along
the connection's own way, and no figure at all on lines that aren't priced
by their distance. Issue #94: Scuol-Tarasp - Müstair showed CHF 11.80 (the
tariff on the 22 km between the two stations) for a ticket SBB sells at
CHF 37.60, by train to Zernez and by bus over the Ofenpass.

The connections are the timetable's answers of 30 November 2026, cut down
to what the site reads (fixtures/connections/): no test asks the timetable.
"""
import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

import combined
import fares
import matching
import transit

FIXTURES = Path(__file__).parent / "fixtures" / "connections"


def _timetable(name):
    return json.loads((FIXTURES / f"{name}.json").read_text())["connections"]


def _connection(name):
    [connection] = transit._simplified(_timetable(name), 1)
    return connection


def _stations(name):
    """The connection's two end stations, as transit.py resolves a station."""
    [raw] = _timetable(name)
    return [
        {"id": end["station"]["id"], "name": end["station"]["name"],
         "lat": end["station"]["coordinate"]["x"], "lon": end["station"]["coordinate"]["y"]}
        for end in (raw["from"], raw["to"])
    ]


def _fare(name):
    return fares.fare_for_connection(*_stations(name), _connection(name))


def _straight_line_fare(name):
    a, b = _stations(name)
    return fares.fare_for_straight_km(matching.haversine_km(a["lat"], a["lon"], b["lat"], b["lon"]))


@pytest.fixture(autouse=True)
def no_request(monkeypatch):
    monkeypatch.setattr(fares.requests, "post", lambda *a, **k: pytest.fail("a fare was asked for over the network"))


def test_each_leg_says_how_far_it_goes():
    legs = _connection("scuol_tarasp_mustair")["legs"]
    assert [(leg["category"], leg["operator"]["code"]) for leg in legs] == [("R", "RHB"), ("B", "PAG")]
    # Along its stops, and in a straight line between its ends: the train
    # down the valley to Zernez, the bus over the Ofenpass.
    assert [(leg["path_km"], leg["straight_km"]) for leg in legs] == [(23.0, 18.4), (33.4, 28.3)]
    # The whole way is two and a half times the 22 km between the two stations.
    a, b = _stations("scuol_tarasp_mustair")
    assert sum(leg["path_km"] for leg in legs) > 2.5 * matching.haversine_km(a["lat"], a["lon"], b["lat"], b["lon"])


def test_a_leg_without_its_stops_has_no_distance():
    [raw] = _timetable("lausanne_geneve")
    del raw["sections"][0]["journey"]["passList"]
    [connection] = transit._simplified([raw], 1)
    assert (connection["legs"][0]["path_km"], connection["legs"][0]["straight_km"]) == (None, None)


def test_scuol_tarasp_mustair_gets_no_figure():
    # A third of the real price was shown; the straight-line tariff still says so.
    assert _straight_line_fare("scuol_tarasp_mustair")["full_chf"] == 11.80
    assert _fare("scuol_tarasp_mustair") is None


def test_a_mountain_railway_gets_no_figure():
    # Visp - Zermatt: 33 km of line, sold at about three times the tariff for 33 km.
    assert [leg["operator"]["code"] for leg in _connection("visp_zermatt")["legs"]] == ["MGB"]
    assert _fare("visp_zermatt") is None


@pytest.mark.parametrize("leg, priced", [
    ({"category": "IC", "operator": {"code": "SBB"}, "path_km": 96.0}, True),
    ({"category": "S", "operator": {"code": "BLS"}, "path_km": 12.0}, True),
    ({"category": "R", "operator": {"code": "RHB"}, "path_km": 23.0}, False),   # a mountain railway
    ({"category": "R", "operator": {"code": "rhb"}, "path_km": 23.0}, False),   # however its code is written
    ({"category": "GB", "operator": {"code": "TV"}, "path_km": 2.2}, False),    # a gondola
    ({"category": "BAT", "operator": {"code": "CGN"}, "path_km": 14.0}, False), # a boat
    ({"category": "B", "operator": {"code": "TL"}, "path_km": 3.1}, True),      # a bus across town
    ({"category": "B", "operator": {"code": "PAG"}, "path_km": 19.9}, True),
    ({"category": "B", "operator": {"code": "PAG"}, "path_km": 20.0}, False),   # a long bus line
    ({"category": "B", "operator": None, "path_km": None}, True),               # nothing known against it
])
def test_which_legs_are_priced_by_their_distance(leg, priced):
    assert fares.priced_by_distance(leg) is priced


def test_one_such_leg_is_enough():
    train = {"category": "IC", "operator": {"code": "SBB"}, "path_km": 96.0, "straight_km": 96.0}
    bus = {"category": "B", "operator": {"code": "PAG"}, "path_km": 33.4, "straight_km": 28.3}
    assert fares.estimate_for_legs([train]) == (True, fares.fare_for_straight_km(96.0))
    assert fares.estimate_for_legs([train, bus]) == (True, None)


def test_a_train_along_the_lake_keeps_its_price():
    # Lausanne - Genève, one train: what the straight line gave already.
    fare = _fare("lausanne_geneve")
    assert fare == _straight_line_fare("lausanne_geneve")
    assert (fare["full_chf"], fare["half_chf"], fare["approximate"], fare["source"]) == (23.80, 11.90, True, "t601")


def test_a_connection_through_a_junction_is_priced_along_its_way():
    # Vevey - Zürich by Lausanne and Biel: 215 km of line for 164 km in a straight line.
    legs = _connection("vevey_zurich")["legs"]
    assert len(legs) == 2 and all(fares.priced_by_distance(leg) for leg in legs)
    fare, straight = _fare("vevey_zurich"), _straight_line_fare("vevey_zurich")
    assert (straight["full_chf"], fare["full_chf"]) == (64.0, 71.0)
    assert fare["approximate"] is True
    # Each leg: along its stops, or the straight line between its ends when that gives more.
    assert fare["tariff_km"] == pytest.approx(sum(
        max(leg["path_km"] * fares.TARIFF_KM_PER_PATH_KM, leg["straight_km"] * fares.TARIFF_KM_PER_STRAIGHT_KM) for leg in legs
    ), abs=0.1)


def test_without_the_legs_distances_the_straight_line_is_all_there_is():
    # A connection as it was kept before the legs said how far they go.
    connection = _connection("lausanne_geneve")
    for leg in connection["legs"]:
        leg.pop("path_km"), leg.pop("straight_km")
    assert fares.fare_for_connection(*_stations("lausanne_geneve"), connection) == _straight_line_fare("lausanne_geneve")
    assert fares.fare_for_connection(*_stations("lausanne_geneve"), {"legs": []}) == _straight_line_fare("lausanne_geneve")
    assert fares.fare_for_connection(None, _stations("lausanne_geneve")[1], connection) is None


def test_the_real_fare_is_given_on_a_mountain_line_too(monkeypatch):
    monkeypatch.setenv("OJP_API_KEY", "test-key")
    monkeypatch.setattr(fares, "ask_ojp_full_fare", lambda from_station, to_station, when: 37.60)
    fare = _fare("scuol_tarasp_mustair")
    assert (fare["full_chf"], fare["half_chf"], fare["approximate"], fare["source"]) == (37.60, 18.80, True, "ojp")


def test_a_search_gives_public_transport_without_a_price_there(monkeypatch):
    def option(name):
        stations = iter(_stations(name))
        monkeypatch.setattr(transit, "resolve_station", lambda *a, **k: next(stations))
        monkeypatch.setattr(transit, "get_connections", lambda *a, **k: transit._simplified(_timetable(name), 3))
        return transit.transit_option_for_trip(0, 0, 0, 0, "2026-12-11T10:00")

    mountain = option("scuol_tarasp_mustair")
    assert mountain["fare"] is None
    # The connection is there all the same, with its link to the ticket shop.
    assert "day=2026-12-11" in mountain["connections"][0]["booking_url"]
    assert option("lausanne_geneve")["fare"]["full_chf"] == 23.80


def test_the_public_transport_part_of_a_combined_trip_is_priced_the_same_way():
    # A ride to Scuol-Tarasp, then public transport to Müstair: the car is at
    # the station a quarter of an hour before the 10:33 train.
    def leg(name):
        connection = _connection(name)
        leaves = datetime.fromisoformat(connection["departure"]).replace(tzinfo=None)
        at_the_stop = {"time": leaves - timedelta(minutes=15)}
        candidate = {"shape": combined.RIDE_FIRST, "part": {"pickup": {"time": leaves - timedelta(minutes=45)}, "dropoff": at_the_stop}}
        stop, end = _stations(name)
        return combined._leg(candidate, stop, end, [connection])

    mountain = leg("scuol_tarasp_mustair")
    assert mountain["connection"]["departure"].startswith("2026-12-11T10:33") and mountain["fare"] is None
    assert leg("lausanne_geneve")["fare"]["full_chf"] == 23.80


def test_a_combined_trip_never_waits_for_the_price_service(monkeypatch):
    # The search has a few seconds for all its timetable lookups: the leg
    # takes the price if it is known, asks for it otherwise, and goes on.
    import threading

    answer = threading.Event()

    def ask(from_station, to_station, when):
        assert answer.wait(timeout=10)
        return 21.40

    monkeypatch.setenv("OJP_API_KEY", "test-key")
    monkeypatch.setattr(fares, "ask_ojp_full_fare", ask)
    connection = _connection("lausanne_geneve")
    leaves = datetime.fromisoformat(connection["departure"]).replace(tzinfo=None)
    candidate = {"shape": combined.RIDE_FIRST, "part": {"pickup": {"time": leaves - timedelta(minutes=45)},
                                                        "dropoff": {"time": leaves - timedelta(minutes=15)}}}
    stop, end = _stations("lausanne_geneve")

    first = combined._leg(candidate, stop, end, [connection])  # returns while the service hasn't answered
    assert (first["fare"]["source"], first["fare"]["full_chf"]) == ("t601", 23.80)
    answer.set()
    assert fares.fare_for_connection(stop, end, connection, wait_s=5)["source"] == "ojp"
    again = combined._leg(candidate, stop, end, [connection])
    assert (again["fare"]["source"], again["fare"]["full_chf"]) == ("ojp", 21.40)
