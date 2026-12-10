"""
Watching the outside services the site depends on (docs/outside-services.md).

When one of them fails, a line goes to the log, which the server sends to
CloudWatch Logs (deploy/compose.yaml):

    upstream_failure service=transport_opendata source=traffic status=503
    upstream_failure service=geoadmin source=check error=timeout

Two things write these lines:

  - "traffic": the calls the site makes for its users. The code around a
    call says so with watched(), or with answered() / failed() /
    aws_failed() where it reads the answer's status itself. The call then
    fails as it did before: this only records it.
  - "check": every CHECK_INTERVAL_S, run_checks() asks each service a small,
    fixed question (CHECKS). The site's traffic alone would say nothing for
    hours, and the server never sees the calls the visitors' browsers make
    (address search, the map). Switched on with UPSTREAM_CHECKS=on, off when
    it is missing: tests and a developer's machine ask nothing.

A failure is a service that can't be reached or doesn't answer in time, an
answer that can't be read, or the statuses of FAILING_STATUSES: the service's
own errors (5xx), too many requests (429), and a key that is refused (401,
403). Another 4xx is an answer about that one request ("no such place") and
is not recorded; a check counts any error, since its question is a good one.

A service that keeps failing gets one line every LOG_EVERY_S at most; the
next line says how many were left out (more=...).

Each round of checks ends with a line of its own, "upstream_checks_done",
whatever it found: see run_round().
"""
import asyncio
import logging
import os
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Callable, NamedTuple

import requests

logger = logging.getLogger("uvicorn.error")

# The services, by the name their lines carry.
TRANSIT = "transport_opendata"  # transport.opendata.ch: stops and connections
OJP = "ojp"  # opentransportdata.swiss: ticket prices
GEOADMIN = "geoadmin"  # geo.admin.ch: address search, from the browser
NOMINATIM = "nominatim"  # nominatim.openstreetmap.org: the town clicked on the map, from the browser
OSM_TILES = "osm_tiles"  # tile.openstreetmap.org: the map's images, from the browser
UNPKG = "unpkg"  # unpkg.com: the map library, from the browser
GOOGLE = "google_sign_in"
APPLE = "apple_sign_in"
SES = "ses"  # Amazon SES: emails
S3 = "s3"  # Amazon S3: profile photos
OSRM = "osrm"  # our own routing server (deploy/compose.yaml)
PLACES = "places"  # our own index of named places (places.py), fetched at each deploy

SWITCH_ENV = "UPSTREAM_CHECKS"
CHECK_INTERVAL_S = 300
CHECK_TIMEOUT_S = 10
LOG_EVERY_S = 60.0

# A check's question for the services the server never asks otherwise.
GEOADMIN_URL = "https://api3.geo.admin.ch/rest/services/api/SearchServer"
NOMINATIM_STATUS_URL = "https://nominatim.openstreetmap.org/status"
OSM_TILE_URL = "https://tile.openstreetmap.org/0/0/0.png"
LEAFLET_URL = "https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"  # as in frontend/index.html
# The price of this trip is asked for: two stations of the main line.
OJP_CHECK_FROM = {"id": "8501120", "name": "Lausanne"}
OJP_CHECK_TO = {"id": "8501008", "name": "Genève"}
# A few hundred metres in Bern, for the routing server.
OSRM_CHECK_ROUTE = "7.4474,46.9480;7.4500,46.9500"


def failing(status: int) -> bool:
    """Whether an answer's HTTP status says the service itself is failing
    (FAILING_STATUSES in this module's description)."""
    return status >= 500 or status in (401, 403, 429)


# ---------------------------------------------------------------------
# The log lines
# ---------------------------------------------------------------------
_lock = threading.Lock()
# By service: when its last line was written, and the failures left out since.
_written: dict[str, tuple[float, int]] = {}
# The check being run in this thread, if any: its failure is recorded once,
# by run_checks(), not also by the code it goes through.
_checking: ContextVar[bool] = ContextVar("upstream_checking", default=False)


def failed(service: str, status: int | None = None, error: str | None = None, source: str = "traffic") -> None:
    """Record a failure of `service`: the status it answered, or what went
    wrong in a word."""
    now = time.monotonic()
    with _lock:
        last, left_out = _written.get(service, (None, 0))
        if last is not None and now - last < LOG_EVERY_S:
            _written[service] = (last, left_out + 1)
            return
        _written[service] = (now, 0)
    fields = [f"service={service}", f"source={source}"]
    if status is not None:
        fields.append(f"status={status}")
    if error:
        fields.append(f"error={error}")
    if left_out:
        fields.append(f"more={left_out}")
    logger.warning("upstream_failure %s", " ".join(fields))


def forget() -> None:
    """Forget what was written before (tests)."""
    with _lock:
        _written.clear()


def _problem(e: Exception) -> tuple[int | None, str | None]:
    """An exception as (status, error): one of them, or neither for an HTTP
    error whose status isn't a failure of the service."""
    if isinstance(e, requests.HTTPError) and e.response is not None:
        return e.response.status_code, None
    if isinstance(e, requests.Timeout):
        return None, "timeout"
    if isinstance(e, requests.ConnectionError):
        return None, "connection"
    if isinstance(e, requests.exceptions.InvalidJSONError):
        return None, "unreadable"
    if isinstance(e, Unexpected):
        return None, "unexpected"
    return None, type(e).__name__


@contextmanager
def watched(service: str, unreadable: tuple[type[Exception], ...] = ()):
    """Around one call to `service` with `requests`, raise_for_status() and
    the reading of its answer: a failure is recorded, then raised as before.
    `unreadable`: what reading an answer that isn't the expected one raises,
    besides requests' own error for JSON."""
    try:
        yield
    except (requests.RequestException, *unreadable) as e:
        if not _checking.get():
            status, error = _problem(e) if isinstance(e, requests.RequestException) else (None, "unreadable")
            if error or failing(status):
                failed(service, status, error)
        raise


def answered(service: str, response: requests.Response) -> None:
    """Record the answer of `service` if its status is a failure, for the
    code that reads the status itself."""
    if failing(response.status_code) and not _checking.get():
        failed(service, response.status_code)


def aws_failed(service: str, e: Exception, codes: tuple[str, ...] = ()) -> None:
    """Record what a boto3 call raised, if it is a failure of `service`:
    it couldn't be reached, a failing status, or one of the error `codes`
    that stop the service for everyone (a suspended account). Not the errors
    about one request, such as an address the service refuses."""
    response = getattr(e, "response", None)
    if not isinstance(response, dict):  # botocore's own: the network, the credentials
        failed(service, error=type(e).__name__)
        return
    status = response.get("ResponseMetadata", {}).get("HTTPStatusCode")
    code = response.get("Error", {}).get("Code")
    if code in codes or (isinstance(status, int) and failing(status)):
        failed(service, status if isinstance(status, int) else None, code)


# ---------------------------------------------------------------------
# The checks
# ---------------------------------------------------------------------
class Unexpected(Exception):
    """A check's question was answered, but not with what it asks for."""


def _user_agent() -> str:
    # OpenStreetMap's services ask automated clients to say who they are.
    site = (os.environ.get("PUBLIC_BASE_URL") or "").strip()
    return f"ride-sharing-upstream-check ({site})" if site else "ride-sharing-upstream-check"


def _fetch(url: str, params: dict | None = None, method: str = "GET") -> requests.Response:
    resp = requests.request(method, url, params=params, timeout=CHECK_TIMEOUT_S, headers={"User-Agent": _user_agent()})
    resp.raise_for_status()
    return resp


def _expect(found) -> None:
    if not found:
        raise Unexpected()


def _reachable(url: str, method: str = "GET") -> Callable[[], None]:
    def check() -> None:
        _fetch(url, method=method)

    return check


def _check_transit() -> None:
    import transit

    _expect(transit.ask("locations", {"query": "Bern", "type": "station"}).get("stations"))
    _expect(transit.ask("connections", {"from": "Bern", "to": "Zürich HB", "limit": 1}).get("connections"))


def _check_ojp() -> None:
    import fares

    trips = fares.ojp_trips(OJP_CHECK_FROM, OJP_CHECK_TO)
    _expect(trips)
    fares.ojp_fare_delivery(trips)


def _check_geoadmin() -> None:
    params = {"searchText": "Bern", "type": "locations", "origins": "gg25", "limit": 1, "sr": 4326}
    _expect(_fetch(GEOADMIN_URL, params).json().get("results"))


def _check_sign_in(provider: str) -> Callable[[], None]:
    def check() -> None:
        import social

        _expect(_fetch(social.PROVIDERS[provider]["jwks_url"]).json().get("keys"))

    return check


def _check_osrm() -> None:
    import matching

    answer = _fetch(f"{matching.OSRM_URL}/route/v1/driving/{OSRM_CHECK_ROUTE}", {"overview": "false"}).json()
    _expect(answer.get("code") == "Ok")


def _check_places() -> None:
    # Not an outside service, but one the site can be without: the index is
    # a file a deploy fetches (places_fetch.py), and the pages then show no
    # named places without saying why.
    import places

    _expect(places.available() and places.search("bahnhof bern", limit=1)["features"])


def _has_fare_key() -> bool:
    import fares

    return bool(fares._api_key())


def _offers(provider: str) -> Callable[[], bool]:
    def wanted() -> bool:
        import social

        return social.is_enabled(provider)

    return wanted


class Check(NamedTuple):
    service: str
    ask: Callable[[], None]  # raises unless the service answers as it should
    wanted: Callable[[], bool] = lambda: True  # False while the site doesn't use the service
    every: int = 1  # run in one round out of this many


CHECKS = [
    Check(TRANSIT, _check_transit),
    # The price service is free of charge up to a number of requests a day
    # (fares.py): two requests an hour here.
    Check(OJP, _check_ojp, _has_fare_key, every=3600 // CHECK_INTERVAL_S),
    Check(GEOADMIN, _check_geoadmin),
    Check(NOMINATIM, _reachable(NOMINATIM_STATUS_URL)),
    Check(OSM_TILES, _reachable(OSM_TILE_URL)),
    Check(UNPKG, _reachable(LEAFLET_URL, method="HEAD")),
    Check(GOOGLE, _check_sign_in("google"), _offers("google")),
    Check(APPLE, _check_sign_in("apple"), _offers("apple")),
    Check(OSRM, _check_osrm),
    Check(PLACES, _check_places),
]


def switched_on() -> bool:
    """UPSTREAM_CHECKS: "on", or off (also when missing or empty)."""
    return (os.environ.get(SWITCH_ENV) or "").strip().lower() in ("on", "true", "1", "yes")


def run_checks(round_number: int = 0, checks: list[Check] | None = None) -> list[str]:
    """Ask each service its question, one after the other, and record the
    ones that fail; returns their names. `round_number` counts the runs, for
    the checks that aren't in every one."""
    down = []
    for check in CHECKS if checks is None else checks:
        if round_number % check.every or not check.wanted():
            continue
        token = _checking.set(True)
        try:
            check.ask()
        except Exception as e:
            status, error = _problem(e)
            failed(check.service, status, error, source="check")
            down.append(check.service)
        finally:
            _checking.reset(token)
    return down


def run_round(round_number: int) -> None:
    """One round of the checks, then a line that says it was run:

        upstream_checks_done round=12 failed=0

    Without these lines for a while, an alarm tells that the checks have
    stopped (infra/upstream_alarms.tf): the failures of the services only
    the checks ask would go unseen."""
    down = run_checks(round_number)
    logger.info("upstream_checks_done round=%d failed=%d", round_number, len(down))


async def loop() -> None:
    """Run the checks every CHECK_INTERVAL_S, for as long as the app runs
    (main.py starts it when the checks are switched on)."""
    logger.info("Upstream checks every %d s: %s", CHECK_INTERVAL_S, ", ".join(c.service for c in CHECKS))
    round_number = 0
    while True:
        try:
            await asyncio.to_thread(run_round, round_number)
        except Exception:
            logger.exception("The upstream checks failed")
        round_number += 1
        await asyncio.sleep(CHECK_INTERVAL_S)
