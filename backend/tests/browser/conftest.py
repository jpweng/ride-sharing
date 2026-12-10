"""
What the browser tests share (docs/browser-tests.md): the site served by a
server of its own, on a database of its own, and a headless Chromium that
reaches nothing else.

Like the rest of the suite (../conftest.py), these tests never depend on a
service outside: the server is given addresses nothing answers at for the
road and timetable services, and the browser's requests to any other site
are refused. The map library the page loads from unpkg.com is served from
a copy kept here (vendor/), and a ticket link opens an empty page in place
of sbb.ch.
"""
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest
from browser_helpers import LIBRARIES, ROOT
from playwright.sync_api import Error, sync_playwright

SBB = "https://www.sbb.ch/"
# Nothing listens there: a call to it fails at once.
NOWHERE = "http://127.0.0.1:9"
SERVER_START_S = 30


def pytest_collection_modifyitems(items):
    for item in items:
        if Path(str(item.fspath)).parent == Path(__file__).parent:
            item.add_marker(pytest.mark.browser)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def places_db(tmp_path_factory):
    """Where the tests' server reads its index of named places
    (docs/place-search.md). There is none: a test answers the pages'
    questions about places itself (page.route), or puts an index there for
    its own time (test_browser_own_places.py)."""
    return tmp_path_factory.mktemp("browser-places") / "places.db"


@pytest.fixture(scope="session")
def server(tmp_path_factory, places_db):
    """The site on http://127.0.0.1:<a free port>, on an empty database,
    without demo drives. Its address."""
    folder = tmp_path_factory.mktemp("browser-server")
    env = {
        **os.environ,
        "DB_PATH": str(folder / "site.db"),
        "DEMO_DRIVES": "off",
        "OSRM_URL": NOWHERE,
        "TRANSPORT_API_URL": NOWHERE,
        "PLACES_DB": str(places_db),
    }
    for name in ("OJP_API_KEY", "OJP_FARE_API_KEY", "EMAIL_BACKEND", "PUBLIC_BASE_URL"):
        env.pop(name, None)
    port = _free_port()
    address = f"http://127.0.0.1:{port}"
    log = folder / "server.log"
    with open(log, "w") as out:
        process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "main:app", "--app-dir", str(ROOT / "backend"),
             "--host", "127.0.0.1", "--port", str(port)],
            env=env, stdout=out, stderr=subprocess.STDOUT,
        )
    try:
        deadline = time.monotonic() + SERVER_START_S
        while True:
            try:
                urllib.request.urlopen(f"{address}/api/health", timeout=2).close()
                break
            except OSError:
                if process.poll() is not None or time.monotonic() > deadline:
                    pytest.fail(f"the site didn't start:\n{log.read_text()[-2000:]}")
                time.sleep(0.2)
        yield address
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()


@pytest.fixture(scope="session")
def browser():
    """Headless Chromium. Without it the tests are skipped on a developer's
    machine and fail in CI, where a skipped test would pass unnoticed."""
    with sync_playwright() as playwright:
        try:
            chromium = playwright.chromium.launch()
        except Error as err:
            if os.environ.get("CI"):
                raise
            pytest.skip(f"no browser: run `uv run playwright install chromium` once ({str(err).splitlines()[0]})")
        yield chromium
        chromium.close()


@pytest.fixture
def timezone():
    """The visitor's device time zone; a test overrides it (parametrize "timezone")."""
    return "Europe/Zurich"


@pytest.fixture
def context(browser, server, timezone):
    """A visitor who has never been here: a phone's screen, in Switzerland.
    `context.refused` lists the requests to other sites that were refused."""
    context = browser.new_context(
        base_url=server,
        viewport={"width": 390, "height": 844},
        locale="en-GB",
        timezone_id=timezone,
        # The service worker answers requests itself: a test's own answers
        # (page.route) would never be asked.
        service_workers="block",
    )
    context.refused = []

    def outside(route):
        url = route.request.url
        if url.startswith(server):
            return route.continue_()
        if url in LIBRARIES:
            path, content_type = LIBRARIES[url]
            return route.fulfill(path=path, content_type=content_type)
        if url.startswith(SBB):
            return route.fulfill(content_type="text/html", body="<title>SBB</title>")
        context.refused.append(url)
        return route.abort()

    context.route("**/*", outside)
    yield context
    context.close()


@pytest.fixture
def page(context):
    """A tab of that visitor's. A test fails on an error the page's scripts
    throw, whatever else it checks."""
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    yield page
    assert errors == [], "the page's scripts threw"
