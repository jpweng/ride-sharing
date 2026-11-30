"""
Swiss public transport fares: what the train costs for a trip, 2nd class,
full fare and half fare (with a Halbtax / half-fare travelcard).

The ride prices in pricing.py are capped at the train's full fare, and the
public-transport option of a search shows it. transport.opendata.ch has no
reliable fares, so there are two sources:

1. The national distance tariff (always available, no network): Alliance
   SwissPass's "T601 Allgemeiner Personentarif", edition of 1 June 2026,
   section 11 (Preise). Its price table for 2nd class, full fare, is
   reproduced exactly by fare_for_tariff_km() below:
     - a rate in centimes per km that falls with distance
       (T601_RATES_RP_PER_KM, section 11.1.3), summed km by km;
     - computed at the last km of the distance's zone (T601_ZONES, 11.1.4:
       4 km zones up to 8 km, 2 km up to 30 km, 3 km up to 60 km...);
     - rounded up to 20 centimes, from 69 km up to the next franc (11.2.1);
     - at least CHF 3.00 (11.2.1).
   Half fare is the full fare halved, not rounded, at least CHF 2.20
   (sections 2.4.1 and 11.2.1). E.g. 30 km: CHF 12.60 full, CHF 6.30 half.

   The table is official, but the result is labelled approximate: true,
   because what goes into it is not. The table is applied to "tariff km",
   the distances of the operators' own tariff tables, which we don't have:
     - for a ride (a drive or the part of it a passenger rides), we use the
       road distance of the car's route (OSRM) as the tariff distance
       (TARIFF_KM_PER_ROAD_KM = 1). Between Swiss towns, rail and road
       distances are usually close: both follow the valleys. Mountain lines
       (with surcharged tariff km) and lake detours cost more by train;
     - for a public transport connection, the distance along the stops
       each of its legs calls at (fare_for_connection): the way it really
       goes, which over a pass or through a junction is several times the
       straight line between its two ends. No price at all when a leg is on
       a line that isn't priced by its distance (priced_by_distance: a
       mountain or tourist railway, a cableway, a boat, a long bus line):
       there the tariff's table gives a third of the real price, and the
       passenger is better sent to the ticket shop;
     - between two stations without a connection's legs at hand, the
       straight-line distance times TARIFF_KM_PER_STRAIGHT_KM;
     - some trips are priced otherwise: fare networks (Tarifverbünde, e.g.
       ZVV, Mobilis, Libero) sell zone tickets inside their area, and a few
       main lines have their own route prices. Saver tickets can be cheaper.

2. The price from opentransportdata.swiss, when OJP_API_KEY is set: an
   OJP 2.0 trip request between the two stations, then an OJPFare request
   (the beta price service backed by NOVA, the system that sells Swiss
   tickets) for that trip, 2nd class, adult without travelcard. The
   ordinary ticket is taken as the full fare, not a saver ticket or a day
   pass (parse_ojp_full_fare); the service gives only the cheapest ticket
   of a trip, so several departures are asked for at once (OJP_TRIPS_ASKED). It stays approximate: true: the service is a
   beta that answers from a test system, and says its prices aren't
   binding. Answers are cached per station pair (FARE_CACHE_TTL_S),
   failures more briefly.

   It is never what a search waits for, nor what a bill comes from
   (docs/train-fares.md):
     - a price that isn't known yet is asked for in the background, and the
       search takes it if it is there within OJP_WAIT_S, else the distance
       tariff, this once;
     - the requests are counted, and stay well under the limits the
       service is free of charge below (OJP_MAX_PER_MINUTE, OJP_MAX_PER_DAY);
     - after OJP_PAUSE_AFTER_FAILURES failures in a row it is left alone for
       OJP_PAUSE_S;
     - any error, timeout or unexpected answer falls back to the distance
       tariff.
"""
import hashlib
import json
import logging
import math
import os
import threading
import time
import xml.etree.ElementTree as ET
from collections import deque
from itertools import groupby
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests

import matching
import upstream

logger = logging.getLogger("uvicorn.error")

# ---------------------------------------------------------------------
# The national distance tariff (T601, edition 2026-06-01)
# ---------------------------------------------------------------------
T601_EDITION = "2026-06-01"

# Centimes per km, 2nd class: (last km of the band, rate). Section 11.1.3.
T601_RATES_RP_PER_KM = (
    (4, 46.23),
    (14, 43.93),
    (48, 38.67),
    (150, 27.55),
    (200, 26.70),
    (250, 23.73),
    (300, 21.42),
    (480, 20.87),
    (1500, 20.61),
)

# Zones the price is computed in: (last km, zone width in km). Section 11.1.4.
T601_ZONES = (
    (8, 4),
    (30, 2),
    (60, 3),
    (100, 4),
    (150, 5),
    (300, 10),
    (1500, 20),
)
T601_MAX_KM = 1500

# Section 11.2.1: rounded up to 20 centimes, from this distance up to the franc.
T601_ROUND_CHF = 0.20
T601_ROUND_TO_FRANC_FROM_KM = 69
T601_MIN_FULL_FARE_CHF = 3.00
T601_MIN_HALF_FARE_CHF = 2.20

# Tariff km from the distances we have (see the module docstring).
TARIFF_KM_PER_ROAD_KM = 1.0
TARIFF_KM_PER_STRAIGHT_KM = 1.25
# Along the stops a leg calls at: the track bends a little more between them.
TARIFF_KM_PER_PATH_KM = 1.05

# Lines that aren't priced by their distance: their operators count more
# tariff km than the line is long (mountain surcharges), or sell at prices of
# their own. The distance tariff gives a fraction of what a ticket costs
# there (Visp - Zermatt: CHF 14 for a CHF 38 ticket), so a connection with
# such a leg gets no estimate. A line missing here keeps its low estimate; a
# line here by mistake only loses it.
# Operators, by transport.opendata.ch's code (operators.base_code, upper case).
OWN_PRICE_OPERATORS = frozenset({
    "RHB",   # Rhätische Bahn
    "MGB",   # Matterhorn Gotthard Bahn
    "GGB",   # Gornergrat
    "ZB",    # Zentralbahn (Brünig, Engelberg)
    "MOB",   # Montreux - Berner Oberland
    "BOB",   # Berner Oberland-Bahnen
    "WAB",   # Wengernalpbahn
    "JB",    # Jungfraubahn
    "BLM",   # Lauterbrunnen - Mürren
    "SPB",   # Schynige Platte
    "BRB",   # Brienz Rothorn
    "PB",    # Pilatus
    "RB",    # Rigi
    "FART",  # Centovalli
})
# What a leg is, by the timetable's category: cableways (gondola, cable car,
# chairlift), funiculars, boats, tourist trains and express buses.
OWN_PRICE_CATEGORIES = frozenset({"GB", "PB", "SL", "FUN", "BAT", "PE", "GEX", "BEX", "EXB"})
# A bus that goes this far is a regional line, in the mountains more often
# than not, with surcharged tariff km (Zernez - Müstair over the Ofenpass).
BUS_CATEGORIES = frozenset({"B", "BN", "NFB", "KB", "BUS"})
LONG_BUS_KM = 20.0


def _round_up(chf: float, step: float) -> float:
    # The epsilon keeps 12.60 (= 63 x 0.20 in floating point) from becoming 12.80.
    return round(math.ceil(chf / step - 1e-9) * step, 2)


def _zone_end_km(km: int) -> int:
    """The last km of the T601 zone `km` falls in (1-4 -> 4, 29-30 -> 30, 31-33 -> 33)."""
    start = 1
    for last_km, width in T601_ZONES:
        if km <= last_km:
            return start + math.ceil((km - start + 1) / width) * width - 1
        start = last_km + 1
    return T601_MAX_KM


def t601_full_fare_chf(tariff_km: float) -> float:
    """2nd class full fare of the T601 price table for a tariff distance."""
    km = min(max(1, math.ceil(tariff_km - 1e-9)), T601_MAX_KM)
    end = _zone_end_km(km)
    centimes, counted = 0.0, 0
    for last_km, rate in T601_RATES_RP_PER_KM:
        in_band = min(end, last_km) - counted
        if in_band <= 0:
            break
        centimes += in_band * rate
        counted += in_band
    step = 1.0 if end >= T601_ROUND_TO_FRANC_FROM_KM else T601_ROUND_CHF
    return max(T601_MIN_FULL_FARE_CHF, _round_up(centimes / 100.0, step))


def half_fare_chf(full_fare_chf: float) -> float:
    """Half fare: the full fare halved, not rounded, at least CHF 2.20 (T601 2.4.1)."""
    return max(T601_MIN_HALF_FARE_CHF, round(full_fare_chf / 2.0, 2))


def _fare(full_chf: float, source: str, approximate: bool, tariff_km: float | None = None) -> dict:
    return {
        "full_chf": full_chf,
        "half_chf": half_fare_chf(full_chf),
        "approximate": approximate,
        # "t601": distance tariff, "ojp": opentransportdata.swiss, "parts": the
        # tickets of the trip's parts added up (fare_in_parts)
        "source": source,
        "tariff_km": round(tariff_km, 1) if tariff_km is not None else None,
    }


def fare_for_road_km(road_km: float | None) -> dict | None:
    """Approximate train fare for a trip of `road_km` by road; None if unknown."""
    if road_km is None or road_km <= 0:
        return None
    tariff_km = road_km * TARIFF_KM_PER_ROAD_KM
    return _fare(t601_full_fare_chf(tariff_km), "t601", True, tariff_km)


def fare_for_straight_km(straight_km: float) -> dict:
    """Approximate train fare between two points `straight_km` apart."""
    tariff_km = max(straight_km, 0.1) * TARIFF_KM_PER_STRAIGHT_KM
    return _fare(t601_full_fare_chf(tariff_km), "t601", True, tariff_km)


def priced_by_distance(leg: dict) -> bool:
    """Whether the distance tariff says anything about a leg of a connection
    ({category, operator, path_km}, as transit.py gives them): not on a line
    with prices of its own (OWN_PRICE_OPERATORS, OWN_PRICE_CATEGORIES), nor
    on a long bus line (LONG_BUS_KM)."""
    category = (leg.get("category") or "").upper()
    operator = ((leg.get("operator") or {}).get("code") or "").upper()
    if category in OWN_PRICE_CATEGORIES or operator in OWN_PRICE_OPERATORS:
        return False
    return not (category in BUS_CATEGORIES and (leg.get("path_km") or 0.0) >= LONG_BUS_KM)


def _leg_tariff_km(leg: dict) -> float | None:
    """Tariff km of a leg, from how far it goes: along its stops, and at
    least what the straight line between its ends gives (a train that calls
    nowhere in between has only that). None without its distances."""
    path_km, straight_km = leg.get("path_km"), leg.get("straight_km")
    if path_km is None or straight_km is None:
        return None
    return max(path_km * TARIFF_KM_PER_PATH_KM, straight_km * TARIFF_KM_PER_STRAIGHT_KM)


def estimate_for_legs(legs: list[dict]) -> tuple[bool, dict | None]:
    """The distance tariff for a connection's legs: (True, the fare), or
    (True, None) when a leg isn't priced by its distance, so there is no
    estimate to give. (False, None) when the legs don't say how far they go:
    the caller has only the two stations then."""
    if not legs:
        return False, None
    if not all(priced_by_distance(leg) for leg in legs):
        return True, None
    tariff_kms = [_leg_tariff_km(leg) for leg in legs]
    if any(km is None for km in tariff_kms):
        return False, None
    tariff_km = sum(tariff_kms)
    return True, _fare(t601_full_fare_chf(tariff_km), "t601", True, tariff_km)


# ---------------------------------------------------------------------
# Real fares from OJP (opentransportdata.swiss), optional
# ---------------------------------------------------------------------
OJP_TRIP_URL = os.environ.get("OJP_TRIP_URL", "https://api.opentransportdata.swiss/ojp20")
OJP_FARE_URL = os.environ.get("OJP_FARE_URL", "https://api.opentransportdata.swiss/ojpfare/")
OJP_TIMEOUT_S = 4
OJP_REQUESTOR_REF = "ride-and-rail"

OJP_NS = "http://www.vdv.de/ojp"
SIRI_NS = "http://www.siri.org.uk/siri"
ET.register_namespace("", OJP_NS)
ET.register_namespace("siri", SIRI_NS)

FARE_CACHE_TTL_S = 24 * 3600
FARE_CACHE_FAILURE_TTL_S = 10 * 60
FARE_CACHE_MAX_ENTRIES = 5000

# How long a search waits for a price that isn't known yet (the service
# takes about 1.5 s for one). Past that it shows the distance tariff, and
# the price is there for the next search.
OJP_WAIT_S = 2.0
# The service gives one ticket per class for a trip, the cheapest: a saver
# ticket wherever one is on sale, which is most trains outside the rush
# hours. The ordinary ticket costs the same on every train, so a price is
# asked for this many departures at once, from OJP_ASKED_FROM_HOUR on the
# next working day: some of them have no saver ticket (seen for the four
# trips of admin.py's check, 30 November 2026).
OJP_TRIPS_ASKED = 8
OJP_ASKED_FROM_HOUR = 6
OJP_LOOKUPS_AT_ONCE = 4
# The service is free of charge below 50 requests a minute and 20,000 a day
# for a key, and billed above (opentransportdata.swiss, "Limits and costs").
# A price is two requests. These stay well under both: past them no price
# is asked for until the minute or the day (UTC) is over.
OJP_MAX_PER_MINUTE = 30
OJP_MAX_PER_DAY = 10_000
# After this many failures in a row, no request for this long: a service
# that is down, or whose answers changed, isn't asked again by every search.
OJP_PAUSE_AFTER_FAILURES = 5
OJP_PAUSE_S = 15 * 60
# Tickets that aren't the ordinary one, by the service's product number or
# name: the day pass it adds to long trips (2361, "Tageskarte zum Halbtax":
# its documentation says to filter it), other day passes and saver tickets.
OJP_ORDINARY_TICKET = "125"  # "Streckenbillett"
OJP_SKIPPED_PRODUCTS = frozenset({"2361"})
OJP_SKIPPED_NAMES = ("tageskarte", "spar")
SWISS_TIME = ZoneInfo("Europe/Zurich")

_cache: dict[tuple[str, str], tuple[float, float | None, bool]] = {}
_cache_lock = threading.Lock()


class _Allowance:
    """How many requests may still go out: at most `per_minute` in any
    minute and `per_day` in a day (UTC)."""

    def __init__(self, per_minute: int, per_day: int):
        self.per_minute, self.per_day = per_minute, per_day
        self.lock = threading.Lock()
        self.recent = deque()
        self.day, self.today = None, 0

    def take(self, requests_wanted: int) -> bool:
        """Counts `requests_wanted` requests, or says no without counting any."""
        now, day = time.monotonic(), datetime.now(timezone.utc).date()
        with self.lock:
            if day != self.day:
                self.day, self.today = day, 0
            while self.recent and self.recent[0] <= now - 60.0:
                self.recent.popleft()
            if len(self.recent) + requests_wanted > self.per_minute or self.today + requests_wanted > self.per_day:
                return False
            self.recent.extend([now] * requests_wanted)
            self.today += requests_wanted
            return True

    def used_today(self) -> int:
        with self.lock:
            return self.today if self.day == datetime.now(timezone.utc).date() else 0


class _Pause:
    """Stops asking for `pause_s` after `after` failures in a row."""

    def __init__(self, after: int, pause_s: float):
        self.after, self.pause_s = after, pause_s
        self.lock = threading.Lock()
        self.failures, self.until = 0, 0.0

    def paused(self) -> bool:
        with self.lock:
            return time.monotonic() < self.until

    def record(self, ok: bool) -> None:
        with self.lock:
            self.failures = 0 if ok else self.failures + 1
            if self.failures >= self.after:
                self.failures, self.until = 0, time.monotonic() + self.pause_s
                logger.warning("OJP fares: %d failures in a row, paused for %d min", self.after, self.pause_s // 60)


_allowance = _Allowance(OJP_MAX_PER_MINUTE, OJP_MAX_PER_DAY)
_pause = _Pause(OJP_PAUSE_AFTER_FAILURES, OJP_PAUSE_S)
_lookups = ThreadPoolExecutor(max_workers=OJP_LOOKUPS_AT_ONCE, thread_name_prefix="ojp-fares")
# The prices being asked for right now, by station pair: asked for once.
_asking: dict[tuple[str, str], Future] = {}


def _api_key() -> str | None:
    return os.environ.get("OJP_API_KEY") or None


def _fare_api_key() -> str | None:
    # The fare service may need a key of its own on the API manager.
    return os.environ.get("OJP_FARE_API_KEY") or _api_key()


def _q(ns: str, tag: str) -> str:
    return f"{{{ns}}}{tag}"


def _now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _post_xml(url: str, key: str, body: str) -> ET.Element:
    # A failure is recorded (upstream.py), then raised.
    with upstream.watched(upstream.OJP, unreadable=(ET.ParseError,)):
        resp = requests.post(
            url,
            data=body.encode("utf-8"),
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/xml; charset=utf-8"},
            timeout=OJP_TIMEOUT_S,
        )
        resp.raise_for_status()
        return ET.fromstring(resp.content)


def _service_request(*payloads: ET.Element) -> str:
    root = ET.Element(_q(OJP_NS, "OJP"), {"version": "2.0"})
    service = ET.SubElement(ET.SubElement(root, _q(OJP_NS, "OJPRequest")), _q(SIRI_NS, "ServiceRequest"))
    ET.SubElement(service, _q(SIRI_NS, "RequestTimestamp")).text = _now_utc()
    ET.SubElement(service, _q(SIRI_NS, "RequestorRef")).text = OJP_REQUESTOR_REF
    service.extend(payloads)
    return ET.tostring(root, encoding="unicode", xml_declaration=True)


def price_check_time(now: datetime | None = None) -> str:
    """When the departures a price is asked for start: OJP_ASKED_FROM_HOUR
    on the next working day, in Swiss time ("2026-12-01T06:00:00"). Always
    ahead: the service prices no trip that has left."""
    day = (now or datetime.now(SWISS_TIME)).date() + timedelta(days=1)
    while day.weekday() >= 5:  # Saturday, Sunday
        day += timedelta(days=1)
    return f"{day.isoformat()}T{OJP_ASKED_FROM_HOUR:02d}:00:00"


def _utc(when_iso: str) -> str:
    """A time as OJP wants it, "2026-12-11T09:00:00Z". One without an offset
    is Swiss time (the searches'); OJP reads anything else as now."""
    when = datetime.fromisoformat(when_iso)
    if when.tzinfo is None:
        when = when.replace(tzinfo=SWISS_TIME)
    return when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ojp_trip_request_xml(from_id: str, to_id: str, when_iso: str | None = None,
                         from_name: str | None = None, to_name: str | None = None, results: int = 1) -> str:
    request = ET.Element(_q(OJP_NS, "OJPTripRequest"))
    ET.SubElement(request, _q(SIRI_NS, "RequestTimestamp")).text = _now_utc()
    for tag, stop_id, name in (("Origin", from_id, from_name), ("Destination", to_id, to_name)):
        place = ET.SubElement(ET.SubElement(request, _q(OJP_NS, tag)), _q(OJP_NS, "PlaceRef"))
        ET.SubElement(place, _q(SIRI_NS, "StopPointRef")).text = str(stop_id)
        # The schema wants a name next to the reference; the reference decides.
        ET.SubElement(ET.SubElement(place, _q(OJP_NS, "Name")), _q(OJP_NS, "Text")).text = name or "n/a"
    if when_iso:
        try:
            ET.SubElement(request.find(_q(OJP_NS, "Origin")), _q(OJP_NS, "DepArrTime")).text = _utc(when_iso)
        except ValueError:
            pass
    params = ET.SubElement(request, _q(OJP_NS, "Params"))
    ET.SubElement(params, _q(OJP_NS, "NumberOfResults")).text = str(results)
    # The timetable as planned: a price doesn't depend on today's delays.
    ET.SubElement(params, _q(OJP_NS, "UseRealtimeData")).text = "none"
    ET.SubElement(params, _q(OJP_NS, "IncludeIntermediateStops")).text = "true"
    return _service_request(request)


def ojp_fare_request_xml(*trips: ET.Element) -> str:
    """One request for the prices of several trips: a fare request each."""
    requests_ = []
    for trip in trips:
        request = ET.Element(_q(OJP_NS, "OJPFareRequest"))
        ET.SubElement(request, _q(SIRI_NS, "RequestTimestamp")).text = _now_utc()
        ET.SubElement(request, _q(OJP_NS, "TripFareRequest")).append(trip)
        params = ET.SubElement(request, _q(OJP_NS, "Params"))
        ET.SubElement(params, _q(OJP_NS, "FareAuthorityFilter")).text = "ch:1:NOVA"
        ET.SubElement(params, _q(OJP_NS, "PassengerCategory")).text = "Adult"
        ET.SubElement(params, _q(OJP_NS, "FareClass")).text = "secondClass"
        traveller = ET.SubElement(params, _q(OJP_NS, "Traveller"))
        ET.SubElement(traveller, _q(OJP_NS, "PassengerCategory")).text = "Adult"
        # No travelcard, said as an empty list of them. Without a traveller
        # the service prices for a half-fare card, and with a traveller that
        # has no such list it fails (HTTP 500, seen 30 November 2026).
        ET.SubElement(traveller, _q(OJP_NS, "EntitlementProducts"))
        requests_.append(request)
    return _service_request(*requests_)


def parse_ojp_full_fare(delivery: ET.Element) -> float | None:
    """
    The full fare in an OJPFare delivery, which prices one trip or several
    departures of the same trip (a FareResult each): the lowest of what
    each one costs with an ordinary ticket (_trip_full_fare). None when none
    of them has one.
    """
    results = list(delivery.iter(_q(OJP_NS, "FareResult"))) or [delivery]
    prices = [price for result in results if (price := _trip_full_fare(result)) is not None]
    return min(prices) if prices else None


def _trip_full_fare(result: ET.Element) -> float | None:
    """
    What one trip costs: per part of it (TripFareResult, from leg to leg),
    the ordinary 2nd class ticket that needs no travelcard
    (OJP_ORDINARY_TICKET), else the cheapest ticket that is neither a day
    pass nor a saver ticket (a fare network's single ticket). A result
    covering the whole trip wins; otherwise the parts are added up. None if
    there's no usable price. Reads the names of OJP 2.0 and those of OJP 1.0
    (FromTripLegIdRef, TravelClass "second").
    """
    def text(element: ET.Element, *tags: str) -> str:
        # Stripped: the service writes "secondClass " with a space after it.
        return next((found.strip() for tag in tags if (found := element.findtext(_q(OJP_NS, tag)))), "")

    parts: dict[tuple[str, str], tuple[bool, float]] = {}
    for trip_result in result.iter(_q(OJP_NS, "TripFareResult")):
        span = (text(trip_result, "FromLegIdRef", "FromTripLegIdRef"), text(trip_result, "ToLegIdRef", "ToTripLegIdRef"))
        for product in trip_result.iter(_q(OJP_NS, "FareProduct")):
            if text(product, "RequiredCard"):
                continue  # Halbtax and other travelcard prices
            if text(product, "FareClass", "TravelClass") not in ("", "secondClass", "second"):
                continue
            if text(product, "Currency") not in ("", "CHF"):
                continue
            number, name = text(product, "FareProductId"), text(product, "FareProductName").lower()
            if number in OJP_SKIPPED_PRODUCTS or any(word in name for word in OJP_SKIPPED_NAMES):
                continue
            try:
                price = float(text(product, "Price"))
            except ValueError:
                continue
            if price > 0:
                # The ordinary ticket before any other; then the cheapest.
                parts[span] = min((number != OJP_ORDINARY_TICKET, price), parts.get(span, (True, math.inf)))
    if not parts:
        return None

    def leg_order(leg_id: str):
        return (0, int(leg_id), "") if leg_id.isdigit() else (1, 0, leg_id)

    first = min((span[0] for span in parts), key=leg_order)
    last = max((span[1] for span in parts), key=leg_order)
    if (first, last) in parts:
        return round(parts[(first, last)][1], 2)
    return round(sum(price for _, price in parts.values()), 2)


def ojp_trips(from_station: dict, to_station: dict) -> list[ET.Element]:
    """The departures a price is asked for: OJP_TRIPS_ASKED trips between
    two stations ({id, name}) from price_check_time() on."""
    answer = _post_xml(OJP_TRIP_URL, _api_key(), ojp_trip_request_xml(
        from_station["id"], to_station["id"], price_check_time(), from_station.get("name"), to_station.get("name"),
        results=OJP_TRIPS_ASKED,
    ))
    return list(answer.iter(_q(OJP_NS, "Trip")))


def ojp_fare_delivery(trips: list[ET.Element]) -> ET.Element | None:
    """The service's prices for those trips, in one request. None when it
    has none for any of them: it then answers HTTP 400, "There was no valid
    NOVA response" (seen 30 November 2026), which is no failure of its own."""
    try:
        return _post_xml(OJP_FARE_URL, _fare_api_key(), ojp_fare_request_xml(*trips))
    except requests.HTTPError as err:
        if err.response is not None and err.response.status_code == 400:
            return None
        raise


def ask_ojp_full_fare(from_station: dict, to_station: dict) -> float | None:
    """The 2nd class full fare between two stations ({id, name}) as the
    service gives it now: two requests, no cache, no counting. None when it
    knows no trip or no usable price; raises what a failed request or an
    unreadable answer raises. Not for the time of a search: an ordinary
    ticket costs the same all day, and is easier to find in the morning
    (OJP_TRIPS_ASKED)."""
    trips = ojp_trips(from_station, to_station)
    delivery = ojp_fare_delivery(trips) if trips else None
    return parse_ojp_full_fare(delivery) if delivery is not None else None


def _look_up(key: tuple[str, str], from_station: dict, to_station: dict) -> tuple[float | None, bool]:
    """In the background: asks for a price and keeps the answer, a failure
    or no price more briefly. The price, and whether the service answered
    (it may answer without a price the site shows: saver tickets only)."""
    full, answered = None, False
    try:
        full = ask_ojp_full_fare(from_station, to_station)
        answered = True
        _pause.record(True)
    except (requests.RequestException, ET.ParseError, ValueError, KeyError) as err:
        logger.warning("OJP fare %s -> %s failed: %s", key[0], key[1], err)
        _pause.record(False)
    finally:
        now = time.monotonic()
        ttl = FARE_CACHE_TTL_S if full is not None else FARE_CACHE_FAILURE_TTL_S
        with _cache_lock:
            if len(_cache) >= FARE_CACHE_MAX_ENTRIES:
                for old in [k for k, entry in _cache.items() if entry[0] <= now] or list(_cache)[: len(_cache) // 2]:
                    _cache.pop(old, None)
            _cache[key] = (now + ttl, full, answered)
            _asking.pop(key, None)
    return full, answered


def _asked_for(key: tuple[str, str], from_station: dict, to_station: dict) -> Future | None:
    """The lookup of a price that isn't known: the one already running, or
    a new one. None when none may start now (the service is left alone
    after failures, or enough requests went out for this minute or day)."""
    with _cache_lock:
        running = _asking.get(key)
        if running:
            return running
        if _pause.paused() or not _allowance.take(2):  # a trip request and a fare request
            return None
        _asking[key] = _lookups.submit(_look_up, key, from_station, to_station)
        return _asking[key]


def _ojp_full(from_station: dict, to_station: dict, wait_s: float | None = OJP_WAIT_S) -> tuple[float | None, bool]:
    """The service's full fare between two stations when it is known, or
    comes within `wait_s` of being asked for, and whether the service has
    answered: (None, True) is its answer without a price the site shows,
    (None, False) no answer yet or a failure, and the lookup goes on for the
    next time. `wait_s` None: only what is already known, nothing is asked."""
    if not (_api_key() and from_station.get("id") and to_station.get("id")):
        return None, False
    key = (str(from_station["id"]), str(to_station["id"]))
    with _cache_lock:
        hit = _cache.get(key)
    if hit and hit[0] > time.monotonic():
        return hit[1], hit[2]
    if wait_s is None:
        return None, False
    lookup = _asked_for(key, from_station, to_station)
    if lookup is None:
        return None, False
    try:
        return lookup.result(timeout=wait_s)
    except FutureTimeout:
        return None, False


def _ojp_fare(from_station: dict, to_station: dict, wait_s: float | None = OJP_WAIT_S) -> dict | None:
    """The service's price between two stations as a fare, when _ojp_full
    has one."""
    full, _ = _ojp_full(from_station, to_station, wait_s)
    # Not a binding price: the service says so itself.
    return _fare(full, "ojp", True) if full is not None else None


def fare_in_parts(from_station: dict, to_station: dict, legs: list[dict], wait_s: float | None = OJP_WAIT_S) -> dict | None:
    """
    A connection's price as the sum of its parts' tickets, for a connection
    with a leg that isn't priced by its distance (a cableway, a mountain
    railway) when the service gives no ordinary ticket for the whole of it.
    It gives one ticket per trip, the cheapest: where a saver ticket is on
    sale for every departure asked, the ordinary one isn't in its answer
    (Einsiedeln -> Verbier by the gondola, 1 December 2026: four departures,
    four saver tickets, while Einsiedeln -> Le Châble and the gondola alone
    each had their price).

    The parts are the runs of legs priced the same way, each from where the
    one before ended ("to_station" of its last leg, transit._simplified):
    the trains to the valley station, then the cableway. A part's price is
    the service's; without it, the distance tariff for a part priced by its
    distance, and no price at all for the others: None then, as before.
    None too when the legs don't say where they end. The sum is at least
    what a ticket for the whole trip costs, and labelled approximate like
    every price here.
    """
    parts = _parts(from_station, to_station, legs)
    if not parts:
        return None
    if wait_s:
        for _, _, a, b in parts:  # asked for together, then waited for
            _ojp_full(a, b, 0)
    deadline = time.monotonic() + (wait_s or 0)
    total = 0.0
    for by_distance, run, a, b in parts:
        full, _ = _ojp_full(a, b, None if wait_s is None else max(0.0, deadline - time.monotonic()))
        if full is None:
            estimate = estimate_for_legs(run)[1] if by_distance else None
            if not estimate:
                return None
            full = estimate["full_chf"]
        total += full
    return _fare(round(total, 2), "parts", True)


def _parts(from_station: dict, to_station: dict, legs: list[dict]) -> list[tuple[bool, list[dict], dict, dict]]:
    """A connection's parts for fare_in_parts: (priced by its distance, its
    legs, from which station, to which). Empty for a connection that is one
    part (the whole trip, which has no price) or whose legs don't say where
    they end."""
    runs = [(by_distance, list(run)) for by_distance, run in groupby(legs, key=priced_by_distance)]
    if len(runs) < 2:
        return []
    ends = [from_station, *(run[-1].get("to_station") for _, run in runs[:-1]), to_station]
    if not all(end and end.get("id") for end in ends):
        return []
    return [(by_distance, run, a, b) for (by_distance, run), a, b in zip(runs, ends, ends[1:])]


def _being_asked(from_station: dict, to_station: dict) -> bool:
    """Whether the service is being asked for that pair's price right now."""
    with _cache_lock:
        return (str(from_station.get("id")), str(to_station.get("id"))) in _asking


def clear_cache() -> None:
    """Forgets the prices, and what was counted: as when the server starts."""
    global _allowance, _pause
    with _cache_lock:
        running = list(_asking.values())
    for lookup in running:  # they write to the cache when they end
        try:
            lookup.result(timeout=OJP_TIMEOUT_S * 2 + 1)
        except Exception:  # noqa: BLE001 - whatever it ended with, it has ended
            pass
    with _cache_lock:
        _cache.clear()
        _asking.clear()
        _pending.clear()
    _allowance = _Allowance(OJP_MAX_PER_MINUTE, OJP_MAX_PER_DAY)
    _pause = _Pause(OJP_PAUSE_AFTER_FAILURES, OJP_PAUSE_S)


def fare_between_stations(from_station: dict, to_station: dict, when_iso: str | None = None) -> dict | None:
    """
    Train fare between two stations ({id, name, lat, lon}, as transit.py
    resolves them): the price from OJP when configured and it answers in
    time, else the distance tariff on the straight-line distance between them.
    `when_iso`, the time of the trip, changes nothing: a ticket costs the
    same all day.
    """
    if not from_station or not to_station:
        return None
    return _ojp_fare(from_station, to_station) or _straight_line_fare(from_station, to_station)


def _straight_line_fare(from_station: dict, to_station: dict) -> dict | None:
    try:
        straight_km = matching.haversine_km(from_station["lat"], from_station["lon"], to_station["lat"], to_station["lon"])
    except (KeyError, TypeError):
        return None
    return fare_for_straight_km(straight_km)


def fare_for_connection(from_station: dict, to_station: dict, connection: dict, when_iso: str | None = None,
                        wait_s: float | None = OJP_WAIT_S) -> dict | None:
    """
    What a ticket costs for a connection between two stations (a connection
    as transit.get_connections gives them): the price from OJP when
    configured and known, or there within `wait_s` (_ojp_fare), else the
    distance tariff along the connection's legs (estimate_for_legs). None
    when a leg isn't priced by its distance: no figure is better than one
    three times too low, and the connection's link opens the ticket shop.
    Unless the service prices such a connection in parts (fare_in_parts).
    Without the legs' distances, the tariff on the straight line between
    the two stations, as fare_between_stations. `when_iso`, the time of the
    connection, changes nothing: a ticket costs the same all day.
    """
    return connection_fare(from_station, to_station, connection, wait_s)[0]


# The connections whose price a search gave as still being asked for: what
# GET /api/fares/{key} needs to give it once it is known, kept for the
# time a page may ask.
PENDING_KEPT_S = 15 * 60
PENDING_MAX_ENTRIES = 2000
_pending: dict[str, tuple[float, dict, dict, list[dict]]] = {}


def _keep_pending(from_station: dict, to_station: dict, legs: list[dict]) -> str:
    """The key under which a connection is kept for pending_fare: the same
    for the same connection, so two trips with the same leg ask once."""
    what = json.dumps([from_station.get("id"), to_station.get("id"), legs], sort_keys=True, default=str)
    key = hashlib.sha256(what.encode()).hexdigest()[:20]
    now = time.monotonic()
    with _cache_lock:
        if len(_pending) >= PENDING_MAX_ENTRIES:
            for old in [k for k, entry in _pending.items() if entry[0] <= now] or list(_pending)[: len(_pending) // 2]:
                _pending.pop(old, None)
        _pending[key] = (now + PENDING_KEPT_S, from_station, to_station, legs)
    return key


def priced(from_station: dict, to_station: dict, connection: dict, wait_s: float | None = OJP_WAIT_S) -> dict:
    """A connection's price as a search gives it: {"fare", "fare_pending"}.
    "fare_pending" is None, or, while the price is still being asked for
    (connection_fare), the key to ask GET /api/fares/{key} with: the page
    then shows that the price is loading, and "fare" is only what an older
    page shows meanwhile."""
    fare, pending = connection_fare(from_station, to_station, connection, wait_s)
    legs = (connection or {}).get("legs") or []
    return {"fare": fare, "fare_pending": _keep_pending(from_station, to_station, legs) if pending else None}


def pending_fare(key: str, wait_s: float) -> tuple[dict | None, bool] | None:
    """The price of a connection given as pending under `key`, waited for up
    to `wait_s`: (the fare, whether it is still being asked for), as
    connection_fare. None for a key that isn't known (any more)."""
    with _cache_lock:
        kept = _pending.get(key)
    if not kept or kept[0] <= time.monotonic():
        return None
    _, from_station, to_station, legs = kept
    return connection_fare(from_station, to_station, {"legs": legs}, wait_s)


def connection_fare(from_station: dict, to_station: dict, connection: dict,
                    wait_s: float | None = OJP_WAIT_S) -> tuple[dict | None, bool]:
    """
    fare_for_connection's price, and whether it is **still being asked
    for**: the service hasn't answered yet, for the whole trip or for one of
    its parts (fare_in_parts), so the price may be another in a moment. The
    price given meanwhile is what there is without the answer (the distance
    tariff, or none). A page shows that the price is loading and asks again
    (GET /api/fares/{key}, routes/fares.py), instead of showing a figure that
    changes at the next search. Not pending: a price from the service, its
    answer without one, a failure, no key, or too many requests for now.
    `wait_s` is for all of it: the parts are waited for until the same moment.
    """
    if not from_station or not to_station:
        return None, False
    deadline = time.monotonic() + (wait_s or 0)
    full, answered = _ojp_full(from_station, to_station, wait_s)
    if full is not None:
        return _fare(full, "ojp", True), False  # not a binding price: the service says so itself
    pending = _being_asked(from_station, to_station)
    legs = (connection or {}).get("legs") or []
    known, fare = estimate_for_legs(legs)
    if known and fare is None:
        # No estimate, and no ordinary ticket from the service for the whole
        # trip: the tickets of its parts. They are asked for once the service
        # has answered for the whole trip; until then, only if already known.
        left = None if wait_s is None or not answered else max(0.0, deadline - time.monotonic())
        fare = fare_in_parts(from_station, to_station, legs, left)
        if answered:
            pending = any(_being_asked(a, b) for _, _, a, b in _parts(from_station, to_station, legs))
        return fare, pending
    return (fare if known else _straight_line_fare(from_station, to_station)), pending

