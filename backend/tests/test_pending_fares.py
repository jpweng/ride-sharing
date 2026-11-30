"""
A price that is still being asked for (docs/train-fares.md, "A price that
is still loading"): a search says so ("fare_pending", a key) instead of
waiting, and GET /api/fares/{key} gives the price once the service has
answered. Before, the price arrived for the next search only, and a trip
priced in parts showed another figure at each of the first three.
"""
import json
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

import combined
import fares
import transit
from fastapi.testclient import TestClient
from main import app
from routes import fares as fares_route

FIXTURES = Path(__file__).parent / "fixtures" / "connections"
EINSIEDELN, LE_CHABLE, VERBIER = "8503283", "8501579", "8530095"


def _timetable(name):
    return json.loads((FIXTURES / f"{name}.json").read_text())["connections"]


def _connection(name):
    [connection] = transit._simplified(_timetable(name), 1)
    return connection


def _stations(name):
    [raw] = _timetable(name)
    return [
        {"id": end["station"]["id"], "name": end["station"]["name"],
         "lat": end["station"]["coordinate"]["x"], "lon": end["station"]["coordinate"]["y"]}
        for end in (raw["from"], raw["to"])
    ]


@pytest.fixture
def client(isolated_db):
    return TestClient(app)


class Service:
    """The price service, answering from `prices` ({(from id, to id): CHF,
    None for an answer without an ordinary ticket, an exception to fail})
    once `open()` lets it: until then a lookup waits, as with a slow service."""

    def __init__(self, monkeypatch, prices, answering=True):
        self.prices, self.asked = prices, []
        self._answering = threading.Event()
        if answering:
            self._answering.set()
        monkeypatch.setenv("OJP_API_KEY", "test-key")
        monkeypatch.setattr(fares, "ask_ojp_full_fare", self._ask)
        monkeypatch.setattr(fares.requests, "post", lambda *a, **k: pytest.fail("a fare was asked for over the network"))

    def _ask(self, from_station, to_station):
        pair = (from_station["id"], to_station["id"])
        self.asked.append(pair)
        assert self._answering.wait(timeout=10)
        price = self.prices.get(pair)
        if isinstance(price, Exception):
            raise price
        return price

    def asked_for(self, count):
        """Once `count` lookups have reached the service."""
        for _ in range(300):
            if len(self.asked) >= count:
                return
            time.sleep(0.01)
        pytest.fail(f"{len(self.asked)} lookups reached the service, not {count}")

    def open(self):
        self._answering.set()
        for _ in range(300):
            with fares._cache_lock:
                if not fares._asking:
                    return
            time.sleep(0.01)
        pytest.fail("a lookup is still running")


def _priced(name, wait_s=0):
    return fares.priced(*_stations(name), _connection(name), wait_s=wait_s)


def test_a_price_the_service_has_not_given_yet_is_pending(monkeypatch):
    service = Service(monkeypatch, {("8501120", "8501008"): 21.40}, answering=False)
    first = _priced("lausanne_geneve")
    # What an older page shows meanwhile: the distance tariff. And the key to ask with.
    assert (first["fare"]["source"], first["fare"]["full_chf"]) == ("t601", 23.80)
    key = first["fare_pending"]
    assert isinstance(key, str) and len(key) == 20
    # The same connection is the same key: two trips with the same leg ask once.
    assert _priced("lausanne_geneve")["fare_pending"] == key
    assert fares.pending_fare(key, 0.05) == (first["fare"], True)  # still not there

    service.open()
    fare, pending = fares.pending_fare(key, 5)
    assert (fare["source"], fare["full_chf"], pending) == ("ojp", 21.40, False)
    # Known from then on: a search gives it, and nothing is pending.
    assert _priced("lausanne_geneve") == {"fare": fare, "fare_pending": None}
    assert service.asked == [("8501120", "8501008")]


def test_a_price_that_arrives_in_time_is_not_pending(monkeypatch):
    Service(monkeypatch, {("8501120", "8501008"): 21.40})
    answer = _priced("lausanne_geneve", wait_s=5)
    assert (answer["fare"]["source"], answer["fare_pending"]) == ("ojp", None)


def test_nothing_is_pending_without_a_key_or_once_the_service_has_failed(monkeypatch):
    service = Service(monkeypatch, {("8501120", "8501008"): fares.requests.ConnectionError("down")})
    assert _priced("lausanne_geneve", wait_s=5) == {"fare": fares.estimate_for_legs(_connection("lausanne_geneve")["legs"])[1], "fare_pending": None}
    assert _priced("lausanne_geneve")["fare_pending"] is None  # the failure is kept: not asked again at once
    monkeypatch.delenv("OJP_API_KEY")
    fares.clear_cache()
    assert _priced("lausanne_geneve")["fare_pending"] is None
    assert len(service.asked) == 1


def test_nothing_is_pending_when_no_more_may_be_asked_for_now(monkeypatch):
    service = Service(monkeypatch, {("8501120", "8501008"): 21.40})
    monkeypatch.setattr(fares, "_allowance", fares._Allowance(0, 0))
    answer = _priced("lausanne_geneve", wait_s=5)
    assert (answer["fare"]["source"], answer["fare_pending"], service.asked) == ("t601", None, [])


def test_a_trip_priced_in_parts_is_pending_until_its_parts_are_known(monkeypatch):
    service = Service(monkeypatch, {(EINSIEDELN, VERBIER): None, (EINSIEDELN, LE_CHABLE): 116.80, (LE_CHABLE, VERBIER): 6.40},
                      answering=False)
    first = _priced("einsiedeln_verbier")
    key = first["fare_pending"]
    assert first["fare"] is None and key  # the whole trip is being asked for

    service.open()  # no ordinary ticket for the whole trip...
    service._answering.clear()
    second = _priced("einsiedeln_verbier")  # ...so its parts are asked for
    assert second["fare_pending"] == key
    service.asked_for(3)
    # Never a sum of what happens to be known: the page shows that it is loading.
    assert fares.pending_fare(key, 0.05)[1] is True

    service.open()
    fare, pending = fares.pending_fare(key, 5)
    assert (fare["full_chf"], fare["source"], pending) == (123.20, "parts", False)
    assert _priced("einsiedeln_verbier") == {"fare": fare, "fare_pending": None}


def test_one_request_waits_for_the_whole_trip_and_then_for_its_parts(monkeypatch):
    # As GET /api/fares/{key} asks: the answer of the whole trip, then the
    # parts, within the one wait.
    Service(monkeypatch, {(EINSIEDELN, VERBIER): None, (EINSIEDELN, LE_CHABLE): 116.80, (LE_CHABLE, VERBIER): 6.40})
    fare, pending = fares.connection_fare(*_stations("einsiedeln_verbier"), _connection("einsiedeln_verbier"), wait_s=5)
    assert (fare["full_chf"], pending) == (123.20, False)


def test_a_search_marks_the_public_transport_option_and_a_combined_trips_leg(monkeypatch):
    service = Service(monkeypatch, {("8501120", "8501008"): 21.40}, answering=False)
    monkeypatch.setattr(fares, "OJP_WAIT_S", 0.05)
    stations = iter(_stations("lausanne_geneve"))
    monkeypatch.setattr(transit, "resolve_station", lambda *a, **k: next(stations))
    monkeypatch.setattr(transit, "get_connections", lambda *a, **k: transit._simplified(_timetable("lausanne_geneve"), 3))
    option = transit.transit_option_for_trip(0, 0, 0, 0, "2026-12-11T10:00")
    assert option["fare"]["source"] == "t601" and option["fare_pending"]

    connection = _connection("lausanne_geneve")
    leaves = datetime.fromisoformat(connection["departure"]).replace(tzinfo=None)
    candidate = {"shape": combined.RIDE_FIRST, "part": {"pickup": {"time": leaves - timedelta(minutes=45)},
                                                        "dropoff": {"time": leaves - timedelta(minutes=15)}}}
    leg = combined._leg(candidate, *_stations("lausanne_geneve"), [connection])
    assert leg["fare_pending"] == option["fare_pending"]
    assert "fare_pending" in combined.LEG_KEYS
    service.open()


def test_the_page_asks_for_it_by_its_key(client, monkeypatch):
    service = Service(monkeypatch, {("8501120", "8501008"): 21.40}, answering=False)
    key = _priced("lausanne_geneve")["fare_pending"]

    # The service is slow: the answer says the price is still pending, and gives what there is.
    monkeypatch.setattr(fares_route, "FARE_ANSWER_WAIT_S", 0.05)
    slow = client.get(f"/api/fares/{key}").json()
    assert (slow["known"], slow["pending"], slow["fare"]["source"]) == (True, True, "t601")

    service.open()
    answer = client.get(f"/api/fares/{key}").json()
    assert (answer["known"], answer["pending"]) == (True, False)
    assert (answer["fare"]["full_chf"], answer["fare"]["half_chf"], answer["fare"]["source"]) == (21.40, 10.70, "ojp")
    assert len(service.asked) == 1


def test_a_key_the_server_does_not_know_asks_nothing(client, monkeypatch):
    service = Service(monkeypatch, {})
    assert client.get("/api/fares/" + "0" * 20).json() == {"known": False, "fare": None, "pending": False}
    # Nor one that is no key at all.
    assert client.get("/api/fares/8501120-8501008").status_code == 422
    # Kept for a quarter of an hour.
    key = fares._keep_pending(*_stations("lausanne_geneve"), [])
    clock = time.monotonic()
    monkeypatch.setattr(fares.time, "monotonic", lambda: clock + fares.PENDING_KEPT_S + 1)
    assert fares.pending_fare(key, 0) is None
    assert service.asked == []
