"""
Tests for fares.py: the T601 distance tariff against the official price
table, and the optional OJP fare lookup (faked: no network) with its
fallback and cache, the time a search waits for it, and the count that
keeps its requests under the service's free limits.
"""
import os
import threading
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from pathlib import Path

import pytest
import requests

import fares

# T601 "Allgemeiner Personentarif", edition 2026-06-01, section 12
# (Preistabelle): 2nd class, single, full fare, by tariff km.
T601_TABLE = """
1-4 3.00; 5-8 3.80; 9-10 4.60; 11-12 5.40; 13-14 6.40; 15-16 7.20; 17-18 7.80; 19-20 8.60;
21-22 9.40; 23-24 10.20; 25-26 11.00; 27-28 11.80; 29-30 12.60; 31-33 13.60; 34-36 14.80;
37-39 16.00; 40-42 17.20; 43-45 18.40; 46-48 19.40; 49-51 20.40; 52-54 21.20; 55-57 22.00;
58-60 22.80; 61-64 23.80; 65-68 25.00; 69-72 27; 73-76 28; 77-80 29; 81-84 30; 85-88 31;
89-92 32; 93-96 33; 97-100 34; 101-105 36; 106-110 37; 111-115 38; 116-120 40; 121-125 41;
126-130 42; 131-135 44; 136-140 45; 141-145 47; 146-150 48; 151-160 51; 161-170 53;
171-180 56; 181-190 59; 191-200 61; 201-210 64; 211-220 66; 221-230 68; 231-240 71;
241-250 73; 251-260 75; 261-270 77; 271-280 80; 281-290 82; 291-300 84; 301-320 88;
321-340 92; 341-360 96; 361-380 101; 381-400 105; 401-420 109; 421-440 113; 441-460 117;
461-480 121; 481-500 126; 501-520 130; 521-540 134; 541-560 138; 561-580 142; 581-600 146;
601-620 150; 621-640 154; 641-660 159; 661-680 163; 681-700 167; 701-720 171; 721-740 175;
741-760 179; 761-780 183; 781-800 187; 801-820 192; 821-840 196; 841-860 200; 861-880 204;
881-900 208; 901-920 212; 921-940 216; 941-960 220; 961-980 225; 981-1000 229
"""


def _table_rows():
    for row in T601_TABLE.split(";"):
        zone, price = row.split()
        first, last = map(int, zone.split("-"))
        yield first, last, float(price)


@pytest.mark.parametrize("first,last,price", list(_table_rows()))
def test_distance_tariff_reproduces_the_official_table(first, last, price):
    for km in range(first, last + 1):
        assert fares.t601_full_fare_chf(km) == price, km


def test_part_kilometres_count_as_the_next_kilometre():
    assert fares.t601_full_fare_chf(30.0) == 12.60
    assert fares.t601_full_fare_chf(30.2) == 13.60
    assert fares.t601_full_fare_chf(0.3) == 3.00


def test_half_fare_is_half_with_a_minimum():
    assert fares.half_fare_chf(12.60) == 6.30
    assert fares.half_fare_chf(27.00) == 13.50
    assert fares.half_fare_chf(3.00) == fares.T601_MIN_HALF_FARE_CHF


def test_fare_for_road_km_is_labelled_approximate():
    fare = fares.fare_for_road_km(30)
    assert fare == {"full_chf": 12.60, "half_chf": 6.30, "approximate": True, "source": "t601", "tariff_km": 30.0}
    assert fares.fare_for_road_km(None) is None


LAUSANNE = {"id": "8501120", "name": "Lausanne", "lat": 46.5167, "lon": 6.6291}
GENEVE = {"id": "8501008", "name": "Genève", "lat": 46.2102, "lon": 6.1424}

OJP = 'xmlns="http://www.vdv.de/ojp" xmlns:siri="http://www.siri.org.uk/siri"'
TRIP_DELIVERY = f"""<?xml version="1.0" encoding="UTF-8"?>
<OJP {OJP} version="2.0"><OJPResponse><siri:ServiceDelivery><OJPTripDelivery>
  <TripResult><Id>1</Id><Trip><Id>T1</Id><Duration>PT36M</Duration>
    <Leg><Id>1</Id><TimedLeg><LegBoard><siri:StopPointRef>8501120</siri:StopPointRef></LegBoard>
      <LegAlight><siri:StopPointRef>8501008</siri:StopPointRef></LegAlight></TimedLeg></Leg>
  </Trip></TripResult>
</OJPTripDelivery></siri:ServiceDelivery></OJPResponse></OJP>"""


def _fare_delivery(*results):
    body = "".join(
        f"<TripFareResult><FromLegIdRef>{start}</FromLegIdRef><ToLegIdRef>{end}</ToLegIdRef>{products}</TripFareResult>"
        for start, end, products in results
    )
    return (f'<?xml version="1.0"?><OJP {OJP} version="2.0"><OJPResponse><siri:ServiceDelivery>'
            f"<OJPFareDelivery><FareResult><Id>T1</Id>{body}</FareResult></OJPFareDelivery>"
            "</siri:ServiceDelivery></OJPResponse></OJP>")


def _product(price, fare_class="secondClass", card=None, currency="CHF", number="125", name="Streckenbillett"):
    card_xml = f"<RequiredCard>{card}</RequiredCard>" if card else ""
    return (f"<FareProduct><FareProductId>{number}</FareProductId><FareProductName>{name}</FareProductName>"
            f"<Price>{price}</Price><Currency>{currency}</Currency>"
            f"{card_xml}<FareClass>{fare_class}</FareClass></FareProduct>")


# What the service answers for a trip: the ordinary ticket at full and half
# fare and in 1st class, a saver ticket, and the day pass it adds to long trips.
FARE_DELIVERY = _fare_delivery(("1", "1", _product("27.20") + _product("13.60", card="HTA")
                                + _product("46.20", fare_class="firstClass")
                                + _product("19.90", number="84004", name="Sparbillett")
                                + _product("21.00", number="2361", name="Tageskarte zum Halbtax")))


class FakeOjp:
    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = []

    def post(self, url, data=None, headers=None, timeout=None):
        self.calls.append((url, data.decode("utf-8"), headers))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        resp = requests.Response()
        resp.status_code = 200
        resp._content = answer.encode("utf-8")
        return resp


@pytest.fixture
def ojp(monkeypatch):
    def install(*answers):
        fake = FakeOjp(answers)
        monkeypatch.setenv("OJP_API_KEY", "test-key")
        monkeypatch.setattr(fares.requests, "post", fake.post)
        return fake
    return install


def test_without_an_api_key_no_request_is_made(monkeypatch):
    monkeypatch.setattr(fares.requests, "post", lambda *a, **k: pytest.fail("OJP called without a key"))
    fare = fares.fare_between_stations(LAUSANNE, GENEVE)
    assert fare["source"] == "t601"
    assert fare["approximate"] is True
    # ~51 km apart in a straight line, x 1.25 tariff km.
    assert 60 < fare["tariff_km"] < 66


def test_ojp_fare_is_the_ordinary_second_class_ticket_without_a_travelcard(ojp):
    fake = ojp(TRIP_DELIVERY, FARE_DELIVERY)
    fare = fares.fare_between_stations(LAUSANNE, GENEVE, "2026-12-01T08:00")
    # Not the saver ticket, nor the day pass, though both are cheaper. And
    # not a binding price: the service says so, and so does "approximate".
    assert fare == {"full_chf": 27.20, "half_chf": 13.60, "approximate": True, "source": "ojp", "tariff_km": None}

    (trip_url, trip_xml, headers), (fare_url, fare_xml, _) = fake.calls
    assert trip_url == fares.OJP_TRIP_URL and fare_url == fares.OJP_FARE_URL
    assert headers["Authorization"] == "Bearer test-key"
    request = ET.fromstring(fare_xml)
    ns = {"ojp": fares.OJP_NS}
    assert request.find(".//ojp:TripFareRequest/ojp:Trip/ojp:Id", ns).text == "T1"
    assert request.find(".//ojp:Params/ojp:FareClass", ns).text == "secondClass"
    # An adult without a travelcard: the list of cards is there, and empty.
    # (No traveller: half-fare prices. A traveller without the list: the service fails.)
    traveller = request.find(".//ojp:Params/ojp:Traveller", ns)
    assert [child.tag.split("}")[1] for child in traveller] == ["PassengerCategory", "EntitlementProducts"]
    assert len(traveller.find("ojp:EntitlementProducts", ns)) == 0


def test_a_trip_the_service_has_no_price_for_is_no_failure(ojp):
    # It answers HTTP 400 with "There was no valid NOVA response."
    no_price = requests.Response()
    no_price.status_code, no_price.url, no_price._content = 400, fares.OJP_FARE_URL, b"<OJP/>"
    answers = []
    for _ in range(fares.OJP_PAUSE_AFTER_FAILURES + 1):
        answers += [TRIP_DELIVERY, requests.HTTPError(response=no_price)]
    fake = ojp(*answers)
    stations = [{"id": str(8500000 + i), "name": f"Stop {i}", "lat": 46.5 + i / 100, "lon": 6.6} for i in range(fares.OJP_PAUSE_AFTER_FAILURES + 1)]
    for station in stations:
        assert fares.fare_between_stations(LAUSANNE, station)["source"] == "t601"
    # Every pair was asked for: the service wasn't taken for down.
    assert len(fake.calls) == 2 * len(stations) and not fares._pause.paused()
    # Another refusal is one.
    forbidden = requests.Response()
    forbidden.status_code, forbidden.url = 403, fares.OJP_FARE_URL
    with pytest.raises(requests.HTTPError):
        fake.answers += [TRIP_DELIVERY, requests.HTTPError(response=forbidden)]
        fares.ask_ojp_full_fare(LAUSANNE, GENEVE)


def test_the_trip_request_names_the_stations_and_gives_the_time_in_utc():
    ns = {"ojp": fares.OJP_NS, "siri": fares.SIRI_NS}
    request = ET.fromstring(fares.ojp_trip_request_xml("8501120", "8501008", "2026-12-01T08:00", "Lausanne", "Genève"))
    trip = request.find(".//ojp:OJPTripRequest", ns)
    assert [(place.find("siri:StopPointRef", ns).text, place.find("ojp:Name/ojp:Text", ns).text)
            for place in trip.findall("*/ojp:PlaceRef", ns)] == [("8501120", "Lausanne"), ("8501008", "Genève")]
    # 08:00 in Switzerland: 07:00 UTC in winter, 06:00 in summer. The time is the origin's, after its place.
    assert [child.tag.split("}")[1] for child in trip.find("ojp:Origin", ns)] == ["PlaceRef", "DepArrTime"]
    assert trip.find("ojp:Origin/ojp:DepArrTime", ns).text == "2026-12-01T07:00:00Z"
    summer = ET.fromstring(fares.ojp_trip_request_xml("8501120", "8501008", "2026-07-01T08:00:00"))
    assert summer.find(".//ojp:Origin/ojp:DepArrTime", ns).text == "2026-07-01T06:00:00Z"
    assert fares._utc("2026-12-11T10:33:00+0100") == "2026-12-11T09:33:00Z"
    # One trip, as the timetable plans it, with the stops in between (the fare service reads them).
    assert [(p.tag.split("}")[1], p.text) for p in trip.find("ojp:Params", ns)] == [
        ("NumberOfResults", "1"), ("UseRealtimeData", "none"), ("IncludeIntermediateStops", "true"),
    ]
    # Without a time or a name: now, and a placeholder the schema accepts.
    bare = ET.fromstring(fares.ojp_trip_request_xml("8501120", "8501008")).find(".//ojp:OJPTripRequest", ns)
    assert bare.find("ojp:Origin/ojp:DepArrTime", ns) is None and bare.find("ojp:Origin/ojp:PlaceRef/ojp:Name/ojp:Text", ns).text == "n/a"


def test_without_an_ordinary_ticket_the_cheapest_single_ticket_counts():
    # Inside a fare network the service answers with the network's ticket.
    network = _fare_delivery(("1", "1", _product("4.60", number="10972", name="Libero Einzelbillett")
                              + _product("9.20", number="10973", name="Libero Tageskarte")
                              + _product("3.00", number="84015", name="Mobilis Sparbillett")))
    assert fares.parse_ojp_full_fare(ET.fromstring(network)) == 4.60
    only_passes = _fare_delivery(("1", "1", _product("52.00", number="80040", name="Spartageskarte")))
    assert fares.parse_ojp_full_fare(ET.fromstring(only_passes)) is None


REAL_ANSWERS = Path(__file__).parent / "fixtures" / "ojp"


@pytest.mark.parametrize("answer, full_fare", [
    # Four departures: three with a saver ticket (CHF 23.40 to 34.80), one with the ordinary ticket.
    ("fare_delivery_scuol_tarasp_mustair", 37.60),
    # Nine departures: five with a saver ticket, four with the ordinary one.
    ("fare_delivery_lausanne_geneve", 23.80),
])
def test_the_services_own_answers_give_the_ordinary_tickets_price(answer, full_fare):
    # What the service answered on 30 November 2026, as it came.
    delivery = ET.fromstring((REAL_ANSWERS / f"{answer}.xml").read_bytes())
    assert fares.parse_ojp_full_fare(delivery) == full_fare
    # It writes the 2nd class with a space after it, and gives one ticket per class and departure.
    classes = {p.findtext(f"{{{fares.OJP_NS}}}FareClass") for p in delivery.iter(f"{{{fares.OJP_NS}}}FareProduct")}
    assert classes == {"secondClass ", "firstClass"}
    # The cheapest 2nd class ticket in it is a saver ticket, well under the ordinary one.
    cheapest = min(float(p.findtext(f"{{{fares.OJP_NS}}}Price")) for p in delivery.iter(f"{{{fares.OJP_NS}}}FareProduct")
                   if p.findtext(f"{{{fares.OJP_NS}}}FareClass").strip() == "secondClass")
    assert cheapest < full_fare * 0.7


def _departure(trip_id, *products):
    body = "".join(f"<TripFareResult><FromLegIdRef>1</FromLegIdRef><ToLegIdRef>1</ToLegIdRef>{p}</TripFareResult>" for p in products)
    return f"<FareResult><Id>{trip_id}</Id>{body}</FareResult>"


def test_of_several_departures_the_ordinary_ticket_counts_wherever_it_is():
    saver = _product("16.20", number="84004", name="Sparbillett")
    delivery = (f'<OJP {OJP} version="2.0"><OJPFareDelivery>'
                + _departure("T1", saver, _product("40.60", fare_class="firstClass"))
                + _departure("T2", _product("23.80"), _product("40.60", fare_class="firstClass"))
                + _departure("T3", _product("26.40"))  # by another way, at another price: the lower one counts
                + "</OJPFareDelivery></OJP>")
    assert fares.parse_ojp_full_fare(ET.fromstring(delivery)) == 23.80
    # Saver tickets on every departure: no price to show.
    only_savers = f'<OJP {OJP} version="2.0"><OJPFareDelivery>{_departure("T1", saver)}{_departure("T2", saver)}</OJPFareDelivery></OJP>'
    assert fares.parse_ojp_full_fare(ET.fromstring(only_savers)) is None


def test_a_price_is_asked_for_several_morning_departures_at_once(ojp, monkeypatch):
    monkeypatch.setattr(fares, "price_check_time", lambda: "2026-12-01T06:00:00")
    two_trips = TRIP_DELIVERY.replace("</OJPTripDelivery>", TRIP_DELIVERY[TRIP_DELIVERY.index("<TripResult>"):TRIP_DELIVERY.index("</OJPTripDelivery>")].replace("T1", "T2") + "</OJPTripDelivery>")
    fake = ojp(two_trips, FARE_DELIVERY)
    assert fares.ask_ojp_full_fare(LAUSANNE, GENEVE) == 27.20
    ns = {"ojp": fares.OJP_NS, "siri": fares.SIRI_NS}
    (_, trip_xml, _), (_, fare_xml, _) = fake.calls
    trip_request = ET.fromstring(trip_xml)
    assert trip_request.find(".//ojp:Params/ojp:NumberOfResults", ns).text == str(fares.OJP_TRIPS_ASKED) == "8"
    assert trip_request.find(".//ojp:Origin/ojp:DepArrTime", ns).text == "2026-12-01T05:00:00Z"  # 06:00 in Switzerland
    # One fare request, with every trip of the answer in a request of its own.
    service = ET.fromstring(fare_xml).find(".//siri:ServiceRequest", ns)
    requests_ = service.findall("ojp:OJPFareRequest", ns)
    assert [r.find("ojp:TripFareRequest/ojp:Trip/ojp:Id", ns).text for r in requests_] == ["T1", "T2"]
    assert all(r.find("ojp:Params/ojp:Traveller/ojp:EntitlementProducts", ns) is not None for r in requests_)


@pytest.mark.parametrize("now, asked_from", [
    ("2026-11-30T12:00", "2026-12-01T06:00:00"),  # a Monday: tomorrow
    ("2026-12-01T05:00", "2026-12-02T06:00:00"),  # before six: still tomorrow, never today
    ("2026-12-04T23:30", "2026-12-07T06:00:00"),  # a Friday: Monday
    ("2026-12-05T10:00", "2026-12-07T06:00:00"),  # a Saturday
    ("2026-12-06T10:00", "2026-12-07T06:00:00"),  # a Sunday
])
def test_the_departures_asked_for_are_on_the_next_working_morning(now, asked_from):
    assert fares.price_check_time(datetime.fromisoformat(now)) == asked_from
    assert datetime.fromisoformat(fares.price_check_time()) > datetime.now()


def test_an_answer_with_the_older_names_is_read_too():
    # OJP 1.0, as the service's documentation shows it.
    delivery = (f'<OJP {OJP} version="1.0"><OJPFareDelivery><FareResult><TripFareResult>'
                "<FromTripLegIdRef>1</FromTripLegIdRef><ToTripLegIdRef>1</ToTripLegIdRef>"
                "<FareProduct><FareProductId>125</FareProductId><Price>2.80</Price><Currency>CHF</Currency><TravelClass>second</TravelClass></FareProduct>"
                "</TripFareResult><TripFareResult><FromTripLegIdRef>1</FromTripLegIdRef><ToTripLegIdRef>1</ToTripLegIdRef>"
                "<FareProduct><FareProductId>125</FareProductId><Price>4.80</Price><Currency>CHF</Currency><TravelClass>first</TravelClass></FareProduct>"
                "</TripFareResult></FareResult></OJPFareDelivery></OJP>")
    assert fares.parse_ojp_full_fare(ET.fromstring(delivery)) == 2.80


def test_ojp_fare_is_cached_per_station_pair(ojp):
    fake = ojp(TRIP_DELIVERY, FARE_DELIVERY)
    fares.fare_between_stations(LAUSANNE, GENEVE)
    assert fares.fare_between_stations(LAUSANNE, GENEVE)["full_chf"] == 27.20
    assert len(fake.calls) == 2  # one trip request, one fare request


@pytest.mark.parametrize("answers", [
    [requests.Timeout("slow")],
    [requests.ConnectionError("down")],
    ["<not xml"],
    [TRIP_DELIVERY.replace("<Trip>", "<NoTrip>").replace("</Trip>", "</NoTrip>")],
    [TRIP_DELIVERY, _fare_delivery()],
    [TRIP_DELIVERY, _fare_delivery(("1", "1", _product("10.00", currency="EUR")))],
])
def test_ojp_errors_fall_back_to_the_distance_tariff(ojp, answers):
    fake = ojp(*answers)
    fare = fares.fare_between_stations(LAUSANNE, GENEVE)
    assert fare["source"] == "t601"
    assert fare["approximate"] is True
    # The failure is cached too, briefly: no second try right away.
    calls = len(fake.calls)
    fares.fare_between_stations(LAUSANNE, GENEVE)
    assert len(fake.calls) == calls


def test_ojp_fare_parts_are_added_up():
    delivery = ET.fromstring(_fare_delivery(("1", "1", _product("8.00")), ("3", "3", _product("4.20"))))
    assert fares.parse_ojp_full_fare(delivery) == 12.20
    whole = ET.fromstring(_fare_delivery(("1", "3", _product("11.00")), ("1", "1", _product("8.00"))))
    assert fares.parse_ojp_full_fare(whole) == 11.00


def test_env_without_key_by_default():
    # conftest's no_ojp fixture: tests never reach the real service.
    assert "OJP_API_KEY" not in os.environ


# ---------------------------------------------------------------------
# A search never waits long for the price, and the requests are counted
# ---------------------------------------------------------------------
BERN = {"id": "8507000", "name": "Bern", "lat": 46.9490, "lon": 7.4391}
ESTIMATE = {"source": "t601", "approximate": True}


class SlowOjp(FakeOjp):
    """Answers only once let(): a service that takes its time."""

    def __init__(self, answers):
        super().__init__(answers)
        self.go = threading.Event()

    def post(self, *args, **kwargs):
        assert self.go.wait(timeout=10), "the test never let the service answer"
        return super().post(*args, **kwargs)


@pytest.fixture
def slow_ojp(monkeypatch):
    def install(*answers):
        fake = SlowOjp(answers)
        monkeypatch.setenv("OJP_API_KEY", "test-key")
        monkeypatch.setattr(fares.requests, "post", fake.post)
        return fake
    return install


def _source(fare):
    return fare["source"]


def test_a_search_waits_only_so_long_for_the_price(slow_ojp):
    fake = slow_ojp(TRIP_DELIVERY, FARE_DELIVERY)
    connection = {"legs": []}
    # Not there in time: the distance tariff, this once.
    assert _source(fares.fare_for_connection(LAUSANNE, GENEVE, connection, wait_s=0.05)) == "t601"
    # Asked for once, however many searches come meanwhile.
    assert _source(fares.fare_for_connection(LAUSANNE, GENEVE, connection, wait_s=0.05)) == "t601"
    assert fares._allowance.used_today() == 2
    fake.go.set()
    # The lookup went on: the price is there for the next search.
    fare = fares.fare_for_connection(LAUSANNE, GENEVE, connection, wait_s=5)
    assert (fare["source"], fare["full_chf"]) == ("ojp", 27.20)
    assert len(fake.calls) == 2 and fares._allowance.used_today() == 2


def test_a_price_can_be_taken_only_if_it_is_known(slow_ojp):
    fake = slow_ojp(TRIP_DELIVERY, FARE_DELIVERY)
    fake.go.set()
    connection = {"legs": []}
    # wait_s None asks nothing at all.
    assert _source(fares.fare_for_connection(LAUSANNE, GENEVE, connection, wait_s=None)) == "t601"
    assert fake.calls == [] and fares._allowance.used_today() == 0
    # wait_s 0 asks, and doesn't wait: what a combined trip's leg does.
    fares.fare_for_connection(LAUSANNE, GENEVE, connection, wait_s=0)
    assert fares.fare_for_connection(LAUSANNE, GENEVE, connection, wait_s=5)["source"] == "ojp"
    assert fares.fare_for_connection(LAUSANNE, GENEVE, connection, wait_s=None)["source"] == "ojp"
    assert len(fake.calls) == 2


def test_the_requests_stay_under_the_services_free_limits():
    # Free of charge below 50 requests a minute and 20,000 a day for a key.
    assert fares.OJP_MAX_PER_MINUTE < 50 and fares.OJP_MAX_PER_DAY < 20_000
    assert (fares._allowance.per_minute, fares._allowance.per_day) == (fares.OJP_MAX_PER_MINUTE, fares.OJP_MAX_PER_DAY)


def test_the_allowance_counts_by_the_minute_and_by_the_day(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(fares.time, "monotonic", lambda: clock[0])
    allowance = fares._Allowance(per_minute=4, per_day=7)
    assert allowance.take(2) and allowance.take(2)
    assert not allowance.take(2)         # the minute is full
    assert not allowance.take(1)
    clock[0] += 59.0
    assert not allowance.take(2)
    clock[0] += 2.0
    assert allowance.take(2)             # a minute later
    assert allowance.used_today() == 6
    clock[0] += 120.0
    assert not allowance.take(2)         # the day is full: 6 of 7 went out
    assert allowance.take(1) and allowance.used_today() == 7

    class Tomorrow(datetime):
        @classmethod
        def now(cls, tz=None):
            return super().now(tz) + timedelta(days=1)

    monkeypatch.setattr(fares, "datetime", Tomorrow)
    assert allowance.used_today() == 0 and allowance.take(2)


def test_past_the_allowance_no_price_is_asked_for(ojp, monkeypatch):
    fake = ojp(TRIP_DELIVERY, FARE_DELIVERY)
    monkeypatch.setattr(fares, "_allowance", fares._Allowance(per_minute=2, per_day=100))
    assert fares.fare_between_stations(LAUSANNE, GENEVE)["source"] == "ojp"
    # The minute's two requests went out: the next station pair gets the tariff, and no request.
    assert fares.fare_between_stations(LAUSANNE, BERN)["source"] == "t601"
    assert len(fake.calls) == 2
    # Nothing was kept as a failure: it is asked for once there is room again.
    monkeypatch.setattr(fares, "_allowance", fares._Allowance(per_minute=2, per_day=100))
    fake.answers += [TRIP_DELIVERY, FARE_DELIVERY]
    assert fares.fare_between_stations(LAUSANNE, BERN)["source"] == "ojp"


def test_after_failures_in_a_row_the_service_is_left_alone(ojp, monkeypatch):
    stations = [{"id": str(8500000 + i), "name": f"Stop {i}", "lat": 46.5 + i / 100, "lon": 6.6} for i in range(8)]
    fake = ojp(*[requests.ConnectionError("down")] * fares.OJP_PAUSE_AFTER_FAILURES)
    for station in stations[:fares.OJP_PAUSE_AFTER_FAILURES]:
        assert fares.fare_between_stations(LAUSANNE, station)["source"] == "t601"
    assert len(fake.calls) == fares.OJP_PAUSE_AFTER_FAILURES and fares._pause.paused()
    # No request for the next pair, and none counted.
    used = fares._allowance.used_today()
    assert fares.fare_between_stations(LAUSANNE, stations[-1])["source"] == "t601"
    assert len(fake.calls) == fares.OJP_PAUSE_AFTER_FAILURES and fares._allowance.used_today() == used
    # Until the pause is over.
    clock = fares.time.monotonic() + fares.OJP_PAUSE_S + 1
    monkeypatch.setattr(fares.time, "monotonic", lambda: clock)
    fake.answers += [TRIP_DELIVERY, FARE_DELIVERY]
    assert not fares._pause.paused()
    assert fares.fare_between_stations(LAUSANNE, stations[-2])["source"] == "ojp"


def test_an_answer_resets_the_count_of_failures(ojp):
    answers = []
    for _ in range(fares.OJP_PAUSE_AFTER_FAILURES - 1):
        answers.append(requests.Timeout("slow"))
    fake = ojp(*answers, TRIP_DELIVERY, FARE_DELIVERY, *answers)
    stations = [{"id": str(8500000 + i), "name": f"Stop {i}", "lat": 46.5, "lon": 6.6 + i / 100} for i in range(12)]
    for station in stations[:2 * fares.OJP_PAUSE_AFTER_FAILURES - 1]:
        fares.fare_between_stations(LAUSANNE, station)
    assert fake.answers == [] and not fares._pause.paused()
