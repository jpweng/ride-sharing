"""
`admin.py check-fares` (docs/train-fares.md): what the ticket price service
answers for four trips, for a person to read before trusting it with the
site's prices. The service is faked: no test reaches it.
"""
import pytest
import requests

import admin
import fares
from test_fares import FARE_DELIVERY, TRIP_DELIVERY, FakeOjp, _fare_delivery, _product


@pytest.fixture
def service(monkeypatch):
    def install(*answers):
        fake = FakeOjp(answers)
        monkeypatch.setenv("OJP_API_KEY", "test-key")
        monkeypatch.setattr(fares.requests, "post", fake.post)
        return fake
    return install


def _run():
    lines = []
    return admin.check_fares(lines.append), "\n".join(lines)


def test_without_a_key_it_says_so_and_asks_nothing(monkeypatch):
    monkeypatch.setattr(fares.requests, "post", lambda *a, **k: pytest.fail("asked without a key"))
    code, text = _run()
    assert code == 1 and "OJP_API_KEY isn't set" in text


def test_it_prints_each_trips_price_and_every_ticket_it_was_chosen_from(service):
    fake = service(*[TRIP_DELIVERY, FARE_DELIVERY] * len(admin.FARE_CHECKS))
    code, text = _run()
    assert code == 0 and f"{len(admin.FARE_CHECKS)} of {len(admin.FARE_CHECKS)} trips priced." in text
    assert text.startswith(f"Departures asked for: {fares.OJP_TRIPS_ASKED} from {fares.price_check_time()}")
    assert "Lausanne -> Genève (the tariff on the straight line: CHF 23.80)" in text
    assert text.count("full fare: CHF 27.20, half fare CHF 13.60") == len(admin.FARE_CHECKS)
    # The tickets of the answer, the ones passed over too: what to look at when a price seems wrong.
    assert "125 Streckenbillett: CHF 27.20, secondClass, card - (x1)" in text
    assert "84004 Sparbillett: CHF 19.90, secondClass, card -" in text
    assert "125 Streckenbillett: CHF 13.60, secondClass, card HTA" in text
    # Two requests a trip, each naming its stations.
    assert len(fake.calls) == 2 * len(admin.FARE_CHECKS)
    assert "8509268" in fake.calls[6][1] and "Scuol-Tarasp" in fake.calls[6][1]


def test_a_trip_without_a_usable_price_fails_the_check_and_shows_what_came(service):
    saver_only = _fare_delivery(("1", "1", _product("19.90", number="84004", name="Sparbillett")))
    service(TRIP_DELIVERY, saver_only, *[TRIP_DELIVERY, FARE_DELIVERY] * 3)
    code, text = _run()
    assert code == 1 and "3 of 4 trips priced." in text
    assert "no price the site would show, among:" in text and "84004 Sparbillett: CHF 19.90" in text


def test_a_key_that_is_refused_stops_the_check(service):
    refused = requests.Response()
    refused.status_code, refused.url, refused._content = 403, fares.OJP_TRIP_URL, b'{"error": "Access to this API has been disallowed"}'
    fake = service(requests.HTTPError(response=refused))
    code, text = _run()
    assert code == 1 and "refused: HTTP 403" in text and "The key isn't accepted" in text
    assert len(fake.calls) == 1  # the three other trips aren't asked for


def test_a_failure_is_said_and_the_next_trip_is_tried(service):
    service(requests.Timeout("too slow"), *[TRIP_DELIVERY, FARE_DELIVERY] * 3)
    code, text = _run()
    assert code == 1 and "failed: too slow" in text and "3 of 4 trips priced." in text


def test_the_command_touches_no_database(service, monkeypatch):
    service(*[TRIP_DELIVERY, FARE_DELIVERY] * len(admin.FARE_CHECKS))
    monkeypatch.setattr(admin.db, "init_db", lambda: pytest.fail("the check needs no database"))
    assert admin.main(["check-fares"]) == 0
