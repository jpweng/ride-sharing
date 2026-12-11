"""
Tests for the record of the outside services' failures (upstream.py): what
counts as one, the line it leaves in the log, the calls of the site that
write it (public transport, ticket prices, sign-in, email, photos), and the
checks. Offline: every service is faked.
"""
import asyncio
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

import pytest
import requests
from botocore.exceptions import ClientError, EndpointConnectionError
from botocore.stub import Stubber

import fares
import mailer
import main
import photos
import places
import social
import transit
import upstream
from test_places import LINES

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    upstream.forget()
    transit._cache.clear()
    monkeypatch.delenv(upstream.SWITCH_ENV, raising=False)
    yield
    upstream.forget()


@pytest.fixture
def lines(caplog):
    """The failure lines written during the test."""
    caplog.set_level(logging.INFO, logger="uvicorn.error")
    return lambda: [r.getMessage() for r in caplog.records if r.getMessage().startswith("upstream_failure ")]


def _response(status: int, body: bytes = b"{}") -> requests.Response:
    resp = requests.Response()
    resp.status_code = status
    resp._content = body
    resp.url = "https://service.example/"
    return resp


def _answers(status: int, body: bytes = b"{}"):
    return lambda *args, **kwargs: _response(status, body)


def _raises(error: Exception):
    def call(*args, **kwargs):
        raise error
    return call


# ---------------------------------------------------------------------
# What a failure is, and its line
# ---------------------------------------------------------------------
@pytest.mark.parametrize("status, is_failure", [
    (200, False), (301, False), (400, False), (404, False),
    (401, True), (403, True), (429, True), (500, True), (502, True), (503, True), (504, True),
])
def test_the_statuses_that_are_a_failure_of_the_service(status, is_failure):
    assert upstream.failing(status) is is_failure


def test_a_failing_status_is_recorded_and_raised_as_before(lines):
    with pytest.raises(requests.HTTPError):
        with upstream.watched(upstream.NOMINATIM):
            _response(503).raise_for_status()
    assert lines() == ["upstream_failure service=nominatim source=traffic status=503"]


def test_an_answer_about_one_request_is_not_recorded(lines):
    for status in (400, 404):
        with pytest.raises(requests.HTTPError):
            with upstream.watched(upstream.NOMINATIM):
                _response(status).raise_for_status()
    assert lines() == []


@pytest.mark.parametrize("error, word", [
    (requests.ReadTimeout("slow"), "timeout"),
    (requests.ConnectTimeout("slow"), "timeout"),
    (requests.ConnectionError("refused"), "connection"),
])
def test_a_service_that_cannot_be_reached_is_recorded(lines, error, word):
    with pytest.raises(type(error)):
        with upstream.watched(upstream.GEOADMIN):
            raise error
    assert lines() == [f"upstream_failure service=geoadmin source=traffic error={word}"]


def test_an_answer_that_cannot_be_read_is_recorded(lines):
    with pytest.raises(requests.exceptions.JSONDecodeError):
        with upstream.watched(upstream.NOMINATIM):
            _response(200, b"<html>Maintenance</html>").json()
    with pytest.raises(KeyError):
        with upstream.watched(upstream.OJP, unreadable=(KeyError,)):
            {}["Trip"]
    assert lines() == [
        "upstream_failure service=nominatim source=traffic error=unreadable",
        "upstream_failure service=ojp source=traffic error=unreadable",
    ]


def test_an_error_of_our_own_code_is_not_a_failure_of_the_service(lines):
    with pytest.raises(ZeroDivisionError):
        with upstream.watched(upstream.NOMINATIM):
            1 / 0
    assert lines() == []


def test_a_service_that_keeps_failing_gets_a_line_a_minute(lines, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(upstream.time, "monotonic", lambda: now[0])
    for _ in range(4):
        upstream.failed(upstream.TRANSIT, status=503)
    upstream.failed(upstream.NOMINATIM, error="timeout")  # another service: its own line
    now[0] += upstream.LOG_EVERY_S
    upstream.failed(upstream.TRANSIT, status=502)
    now[0] += upstream.LOG_EVERY_S
    upstream.failed(upstream.TRANSIT, status=502)
    assert lines() == [
        "upstream_failure service=transport_opendata source=traffic status=503",
        "upstream_failure service=nominatim source=traffic error=timeout",
        "upstream_failure service=transport_opendata source=traffic status=502 more=3",
        "upstream_failure service=transport_opendata source=traffic status=502",
    ]


def test_the_services_have_names_no_other_starts_with():
    # A search of the log for "service=<name>" finds one service.
    names = sorted(value for name, value in vars(upstream).items()
                   if name.isupper() and isinstance(value, str) and re.fullmatch(r"[a-z0-9_]+", value))
    assert upstream.TRANSIT in names and upstream.OSRM in names and len(names) == 12
    assert not [(a, b) for a in names for b in names if a != b and b.startswith(a)]


# ---------------------------------------------------------------------
# The site's own calls
# ---------------------------------------------------------------------
def test_public_transport_failing_is_recorded_and_the_search_goes_on(lines, monkeypatch):
    monkeypatch.setattr(transit.requests, "get", _answers(503))
    assert transit.nearest_named_station(46.948, 7.4474) is None
    assert transit.get_connections("Bern", "Zürich HB") == []
    monkeypatch.setattr(transit.requests, "get", _raises(requests.ReadTimeout("slow")))
    assert transit.station_for_place("Bern", 46.948, 7.4474) is None
    assert lines() == ["upstream_failure service=transport_opendata source=traffic status=503"]  # the rest: within the minute
    assert upstream._written[upstream.TRANSIT][1] == 2


def test_public_transport_answering_leaves_no_line(lines, monkeypatch):
    monkeypatch.setattr(transit.requests, "get", _answers(200, b'{"stations": [], "connections": []}'))
    assert transit.nearest_named_station(46.948, 7.4474) is None
    assert transit.get_connections("Bern", "Zürich HB") == []
    assert lines() == []


def test_the_price_service_failing_is_recorded(lines, monkeypatch):
    monkeypatch.setattr(fares.requests, "post", _answers(403))
    with pytest.raises(requests.HTTPError):
        fares.ojp_trips(upstream.OJP_CHECK_FROM, upstream.OJP_CHECK_TO)
    assert lines() == ["upstream_failure service=ojp source=traffic status=403"]


def test_the_price_service_answering_something_else_than_xml_is_recorded(lines, monkeypatch):
    monkeypatch.setattr(fares.requests, "post", _answers(200, b"Service unavailable"))
    with pytest.raises(fares.ET.ParseError):
        fares.ojp_trips(upstream.OJP_CHECK_FROM, upstream.OJP_CHECK_TO)
    assert lines() == ["upstream_failure service=ojp source=traffic error=unreadable"]


def test_no_price_for_a_trip_is_no_failure_of_the_price_service(lines, monkeypatch):
    # It answers 400 when it has no price for any of the trips (fares.ojp_fare_delivery).
    monkeypatch.setattr(fares.requests, "post", _answers(400))
    assert fares.ojp_fare_delivery([]) is None
    assert lines() == []


@pytest.mark.parametrize("status, recorded", [(503, True), (401, True), (400, False)])
def test_a_sign_in_provider_failing_is_recorded_a_refused_code_is_not(lines, monkeypatch, status, recorded):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "id")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret")
    monkeypatch.setattr(social.requests, "post", _answers(status, b'{"error": "invalid_grant"}'))
    with pytest.raises(social.SocialError):
        social._exchange("google", "code", {"verifier": "v"}, "https://rideandrail.example")
    assert lines() == ([f"upstream_failure service=google_sign_in source=traffic status={status}"] if recorded else [])


def test_a_sign_in_provider_without_its_keys_is_recorded(lines, monkeypatch):
    monkeypatch.setattr(social, "_jwks_cache", {})
    monkeypatch.setattr(social.requests, "get", _answers(503, b"<html>"))
    with pytest.raises(social.SocialError):
        social._jwks("apple")
    monkeypatch.setattr(social.requests, "get", _answers(200, b'{"keys": [{"kid": "1"}]}'))
    assert social._jwks("apple") == [{"kid": "1"}]
    assert lines() == ["upstream_failure service=apple_sign_in source=traffic status=503"]


@pytest.fixture
def ses(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    backend = mailer.SesBackend("Ride and Rail <no-reply@example.ch>", "eu-north-1")
    with Stubber(backend.client) as stub:
        yield backend, stub


@pytest.mark.parametrize("code, status, line", [
    ("InternalFailure", 500, "status=500 error=InternalFailure"),
    ("TooManyRequestsException", 429, "status=429 error=TooManyRequestsException"),
    ("AccountSuspendedException", 400, "status=400 error=AccountSuspendedException"),
    ("SendingPausedException", 400, "status=400 error=SendingPausedException"),
    ("MessageRejected", 400, None),  # this one email: an address the service refuses
    ("BadRequestException", 400, None),
])
def test_the_email_service_failing_is_recorded_a_refused_email_is_not(lines, ses, code, status, line):
    backend, stub = ses
    stub.add_client_error("send_email", service_error_code=code, http_status_code=status)
    with pytest.raises(mailer.EmailError):
        backend.send("marie@example.ch", "s", "t", "<p>h</p>")
    assert lines() == ([f"upstream_failure service=ses source=traffic {line}"] if line else [])


def test_the_errors_that_stop_every_email_are_ones_the_email_service_has():
    import botocore.session

    sending = botocore.session.get_session().get_service_model("sesv2").operation_model("SendEmail")
    assert set(mailer.SES_STOPPED) <= {shape.name for shape in sending.error_shapes}


def test_the_photo_storage_failing_is_recorded_a_missing_photo_is_not(lines, monkeypatch):
    def error(code, status):
        return ClientError({"Error": {"Code": code}, "ResponseMetadata": {"HTTPStatusCode": status}}, "GetObject")

    class Client:
        answer = None

        def get_object(self, **kw):
            raise self.answer

        put_object = get_object

    import boto3
    monkeypatch.setattr(boto3, "client", lambda service, region_name=None: Client())
    store = photos.S3Storage("ride-photos", "eu-north-1")

    Client.answer = error("NoSuchKey", 404)
    assert store.get("profiles/1-0123456789abcdef.jpg") is None
    assert lines() == []

    Client.answer = error("AccessDenied", 403)
    with pytest.raises(photos.PhotoError):
        store.get("profiles/1-0123456789abcdef.jpg")
    assert lines() == ["upstream_failure service=s3 source=traffic status=403 error=AccessDenied"]

    upstream.forget()
    Client.answer = EndpointConnectionError(endpoint_url="https://s3.eu-north-1.amazonaws.com")
    with pytest.raises(photos.PhotoError):
        store.put("profiles/1-0123456789abcdef.jpg", b"jpeg")
    assert lines()[-1] == "upstream_failure service=s3 source=traffic error=EndpointConnectionError"


# ---------------------------------------------------------------------
# The checks
# ---------------------------------------------------------------------
def test_the_checks_are_off_unless_switched_on(monkeypatch):
    assert not upstream.switched_on()
    for value, on in (("on", True), ("ON", True), ("off", False), ("", False)):
        monkeypatch.setenv(upstream.SWITCH_ENV, value)
        assert upstream.switched_on() is on, value


def test_the_app_runs_the_checks_only_when_they_are_switched_on(monkeypatch):
    started = []

    async def loop():
        started.append(True)

    async def idle():
        await asyncio.sleep(3600)

    monkeypatch.setattr(upstream, "loop", loop)
    monkeypatch.setattr(main, "_maintenance_loop", idle)
    monkeypatch.setattr(main, "_email_loop", idle)

    async def start():
        async with main.lifespan(main.app):
            await asyncio.sleep(0)

    def run():
        # In a thread of its own: the browser tests leave an event loop
        # running in this one.
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(asyncio.run, start()).result()

    run()
    assert started == []
    monkeypatch.setenv(upstream.SWITCH_ENV, "on")
    run()
    assert started == [True]


def test_a_check_that_fails_is_recorded_one_that_passes_is_not(lines):
    def down():
        raise requests.HTTPError(response=_response(404))  # any error counts: the question is a good one

    def empty():
        upstream._expect([])

    checks = [
        upstream.Check(upstream.UNPKG, down),
        upstream.Check(upstream.NOMINATIM, lambda: None),
        upstream.Check(upstream.GEOADMIN, empty),
        upstream.Check(upstream.OSRM, _raises(requests.ConnectionError("refused"))),
    ]
    assert upstream.run_checks(0, checks) == [upstream.UNPKG, upstream.GEOADMIN, upstream.OSRM]
    assert lines() == [
        "upstream_failure service=unpkg source=check status=404",
        "upstream_failure service=geoadmin source=check error=unexpected",
        "upstream_failure service=osrm source=check error=connection",
    ]


def test_a_check_of_a_service_the_site_does_not_use_is_skipped(lines):
    asked = []
    checks = [upstream.Check(upstream.GOOGLE, lambda: asked.append(1), wanted=lambda: False)]
    assert upstream.run_checks(0, checks) == [] and asked == []


def test_a_check_can_run_in_one_round_out_of_several():
    asked = []
    checks = [upstream.Check(upstream.OJP, lambda: asked.append("ojp"), every=3),
              upstream.Check(upstream.NOMINATIM, lambda: asked.append("nominatim"))]
    for round_number in range(6):
        upstream.run_checks(round_number, checks)
    assert asked.count("ojp") == 2 and asked.count("nominatim") == 6


def test_the_price_service_is_checked_once_an_hour_and_only_with_a_key(monkeypatch):
    check = next(c for c in upstream.CHECKS if c.service == upstream.OJP)
    assert check.every * upstream.CHECK_INTERVAL_S == 3600
    monkeypatch.delenv("OJP_API_KEY", raising=False)
    assert not check.wanted()
    monkeypatch.setenv("OJP_API_KEY", "key")
    assert check.wanted()


def test_sign_in_is_checked_only_for_the_providers_on_offer(monkeypatch):
    wanted = {c.service: c.wanted for c in upstream.CHECKS}
    for name in ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "APPLE_CLIENT_ID"):
        monkeypatch.delenv(name, raising=False)
    assert not wanted[upstream.GOOGLE]() and not wanted[upstream.APPLE]()
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "id")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret")
    assert wanted[upstream.GOOGLE]() and not wanted[upstream.APPLE]()


class Services:
    """Every service at once, answering what `broken` (a part of an
    address) doesn't cover with a good answer."""

    GOOD = {
        "locations": b'{"stations": [{"id": "8507000"}]}',
        "connections": b'{"connections": [{}]}',
        "SearchServer": b'{"results": [{}]}',
        "certs": b'{"keys": [{}]}',
        "auth/keys": b'{"keys": [{}]}',
        "route/v1": b'{"code": "Ok"}',
        "ojp20": b'<OJP xmlns="http://www.vdv.de/ojp"><Trip/></OJP>',
        "ojpfare": b"<OJP/>",
    }

    def __init__(self, monkeypatch, broken: str | None = None, status: int = 503):
        self.broken, self.status, self.asked = broken, status, []
        monkeypatch.setattr(requests, "get", lambda url, **kw: self.answer("GET", url, kw))
        monkeypatch.setattr(requests, "post", lambda url, **kw: self.answer("POST", url, kw))
        monkeypatch.setattr(requests, "request", lambda method, url, **kw: self.answer(method, url, kw))

    def answer(self, method, url, kw):
        self.asked.append((method, url, kw))
        if self.broken and self.broken in url:
            return _response(self.status)
        return _response(200, next((body for part, body in self.GOOD.items() if part in url), b"OK"))


@pytest.fixture
def everything_in_use(monkeypatch, tmp_path):
    places.build(LINES, str(tmp_path / "places.db"))
    monkeypatch.setenv(places.DB_ENV, str(tmp_path / "places.db"))
    monkeypatch.setenv("OJP_API_KEY", "key")
    for name in ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "APPLE_CLIENT_ID", "APPLE_TEAM_ID", "APPLE_KEY_ID",
                 "APPLE_PRIVATE_KEY"):
        monkeypatch.setenv(name, "set")


def test_every_check_passes_while_the_services_answer(lines, monkeypatch, everything_in_use):
    services = Services(monkeypatch)
    assert upstream.run_checks(0) == []
    assert lines() == []
    hosts = {urlsplit(url).netloc for _, url, _ in services.asked}
    assert hosts == {
        "transport.opendata.ch", "api.opentransportdata.swiss", "api3.geo.admin.ch",
        "nominatim.openstreetmap.org", "tile.openstreetmap.org", "unpkg.com", "www.googleapis.com",
        "appleid.apple.com", "osrm:5000",
    }
    # Fixed questions, with a time limit; nothing of a visitor's goes out.
    assert all(kw.get("timeout") for _, _, kw in services.asked)
    # The map library isn't downloaded every five minutes.
    assert [method for method, url, _ in services.asked if urlsplit(url).hostname == "unpkg.com"] == ["HEAD"]


@pytest.mark.parametrize("broken, service", [
    ("/locations", upstream.TRANSIT),
    ("/connections", upstream.TRANSIT),
    ("ojp20", upstream.OJP),
    ("ojpfare", upstream.OJP),
    ("geo.admin.ch", upstream.GEOADMIN),
    ("nominatim", upstream.NOMINATIM),
    ("tile.openstreetmap.org", upstream.OSM_TILES),
    ("unpkg.com", upstream.UNPKG),
    ("googleapis.com", upstream.GOOGLE),
    ("appleid.apple.com", upstream.APPLE),
    ("osrm:5000", upstream.OSRM),
])
def test_each_check_tells_its_service_is_down_once(lines, monkeypatch, everything_in_use, broken, service):
    Services(monkeypatch, broken)
    assert upstream.run_checks(0) == [service]
    # One line, by the check: the code it goes through doesn't record it too.
    assert lines() == [f"upstream_failure service={service} source=check status=503"]
    assert upstream._written[service][1] == 0


def test_the_check_of_our_own_place_index_tells_it_is_missing_or_unreadable(lines, monkeypatch, tmp_path):
    # Not an outside service: a file a deploy fetches (places_fetch.py).
    check = [c for c in upstream.CHECKS if c.service == upstream.PLACES]
    monkeypatch.setenv(places.DB_ENV, str(tmp_path / "places.db"))
    assert upstream.run_checks(0, check) == [upstream.PLACES]
    (tmp_path / "places.db").write_bytes(b"not an index" * 500)
    upstream.forget()
    assert upstream.run_checks(0, check) == [upstream.PLACES]
    places.build(LINES, str(tmp_path / "built.db"))
    (tmp_path / "built.db").replace(tmp_path / "places.db")
    assert upstream.run_checks(0, check) == []
    assert lines() == [
        "upstream_failure service=places source=check error=unexpected",
        "upstream_failure service=places source=check error=DatabaseError",
    ]
    places.forget()


def test_a_check_asks_openstreetmap_saying_who_it_is(monkeypatch):
    services = Services(monkeypatch)
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://rideandrail.example")
    upstream.run_checks(0)
    agents = {kw["headers"]["User-Agent"] for _, url, kw in services.asked
              if urlsplit(url).hostname in ("nominatim.openstreetmap.org", "tile.openstreetmap.org")}
    assert len(agents) == 1 and len(services.asked) > 2
    assert agents == {"ride-sharing-upstream-check (https://rideandrail.example)"}


def test_the_checked_addresses_are_the_ones_the_pages_use():
    app_js = (ROOT / "frontend" / "app.js").read_text()
    index = (ROOT / "frontend" / "index.html").read_text()
    assert f'"{upstream.GEOADMIN_URL}"' in app_js
    # Named places come from the site's own index (docs/place-search.md): no outside service.
    assert "photon" not in app_js.lower() and 'const PLACES_URL = "/api/places";' in app_js
    assert upstream.NOMINATIM_STATUS_URL.rsplit("/", 1)[0] + "/reverse" in app_js
    assert "tile.openstreetmap.org/{z}/{x}/{y}.png" in app_js
    assert urlsplit(upstream.OSM_TILE_URL).hostname == "tile.openstreetmap.org"
    assert f'src="{upstream.LEAFLET_URL}"' in index


# ---------------------------------------------------------------------
# Deployment and docs
# ---------------------------------------------------------------------
def test_production_switches_the_checks_on_and_can_switch_them_off():
    compose = (ROOT / "deploy" / "compose.yaml").read_text()
    assert "UPSTREAM_CHECKS: ${UPSTREAM_CHECKS:-on}" in compose
    deploy = (ROOT / ".github" / "workflows" / "deploy.yml").read_text()
    assert "UPSTREAM_CHECKS=%s" in deploy and "vars.UPSTREAM_CHECKS" in deploy


def test_the_doc_names_every_service():
    doc = (ROOT / "docs" / "outside-services.md").read_text()
    for check in upstream.CHECKS:
        assert f"`{check.service}`" in doc, check.service
    for service in (upstream.SES, upstream.S3):
        assert f"`{service}`" in doc, service
    assert "(docs/outside-services.md)" in (ROOT / "README.md").read_text()


def test_every_service_has_its_alarm():
    # infra/upstream_alarms.tf: one alarm per service, counted the way the
    # service is asked.
    terraform = (ROOT / "infra" / "upstream_alarms.tf").read_text()
    listed = terraform.split("upstream_services = {")[1].split("}")[0]
    alarms = dict(re.findall(r"^\s*([a-z0-9_]+)\s*=\s*\"([a-z]+)\"$", listed, re.M))
    expected = {check.service: "checked" if check.every == 1 else "hourly" for check in upstream.CHECKS}
    expected |= {upstream.SES: "traffic", upstream.S3: "traffic"}
    assert alarms == expected
    assert next(c.every for c in upstream.CHECKS if c.service == upstream.OJP) * upstream.CHECK_INTERVAL_S == 3600
    # The filter's phrase is the start of a failure's line.
    assert 'pattern = "\\"upstream_failure service=${each.key} source=\\""' in terraform
    assert upstream_line(upstream.NOMINATIM).startswith("upstream_failure service=nominatim source=")
    # Five-minute periods for the five-minute checks.
    assert f"checked = {{ period = {upstream.CHECK_INTERVAL_S}," in terraform


def upstream_line(service: str) -> str:
    records = []
    handler = logging.Handler()
    handler.emit = records.append
    upstream.logger.addHandler(handler)
    try:
        upstream.forget()
        upstream.failed(service, status=503)
    finally:
        upstream.logger.removeHandler(handler)
    return records[0].getMessage()


def test_each_round_of_checks_ends_with_a_line_whatever_it_found(caplog, monkeypatch):
    caplog.set_level(logging.INFO, logger="uvicorn.error")
    monkeypatch.setattr(upstream, "CHECKS", [
        upstream.Check(upstream.NOMINATIM, lambda: None),
        upstream.Check(upstream.UNPKG, _raises(requests.ConnectionError("refused"))),
    ])
    upstream.run_round(7)
    monkeypatch.setattr(upstream, "CHECKS", [])
    upstream.run_round(8)
    done = [r.getMessage() for r in caplog.records if r.getMessage().startswith("upstream_checks_done")]
    assert done == ["upstream_checks_done round=7 failed=1", "upstream_checks_done round=8 failed=0"]


def test_the_checks_loop_runs_rounds(monkeypatch):
    rounds = []

    class Stop(BaseException):
        pass

    async def sleep(seconds):
        assert seconds == upstream.CHECK_INTERVAL_S
        if len(rounds) == 3:
            raise Stop()

    monkeypatch.setattr(upstream, "run_round", rounds.append)
    monkeypatch.setattr(upstream.asyncio, "sleep", sleep)

    def run():
        with pytest.raises(Stop):
            asyncio.run(upstream.loop())

    with ThreadPoolExecutor(max_workers=1) as pool:  # see the test of the app's start above
        pool.submit(run).result()
    assert rounds == [0, 1, 2]


def test_an_alarm_tells_when_the_checks_stop():
    terraform = (ROOT / "infra" / "upstream_alarms.tf").read_text()
    stopped = terraform.split('resource "aws_cloudwatch_metric_alarm" "upstream_checks_stopped"')[1]
    # It counts the line each round ends with...
    assert 'pattern        = "\\"upstream_checks_done round=\\""' in terraform
    # ...over periods that hold several rounds, and no line is the failure.
    period = int(re.search(r"period\s*=\s*(\d+)", stopped).group(1))
    assert period >= 3 * upstream.CHECK_INTERVAL_S
    assert 'comparison_operator = "LessThanThreshold"' in stopped and 'treat_missing_data  = "breaching"' in stopped
    # No service's alarm counts these lines, and this one counts no failure.
    assert "upstream_failure" not in "upstream_checks_done round=1 failed=1"
