"""
The site as a whole, with nothing answered in the server's place: the pages
load, their scripts run, and a search goes to the server and back.
"""
import re

from browser_helpers import LIBRARIES, ROOT, open_ride_page, set_trip

LAUSANNE = {"name": "Lausanne", "lat": 46.5167, "lon": 6.6291, "kind": "place"}
GENEVE = {"name": "Genève", "lat": 46.2102, "lon": 6.1424, "kind": "place"}


def test_the_search_page_opens_and_a_search_comes_back(page, context):
    open_ride_page(page)
    assert page.title().startswith("Ride and Rail")
    assert page.locator("#name-ride-origin").is_visible() and page.locator("#name-ride-destination").is_visible()
    assert page.locator("#ride-results").is_hidden()

    set_trip(page, LAUSANNE, GENEVE)
    # An empty database, and no timetable to ask: nothing is found, and the
    # page offers to ask drivers.
    page.wait_for_function("lastResults && lastResults.data.combined_matches !== STILL_SEARCHING && lastResults.data.transit_option !== STILL_SEARCHING")
    assert page.locator("#ride-matches .match-card").count() == 0
    assert page.locator("#ride-ask").is_visible()
    # The page asked no other site for anything but the map's pictures and the library kept here.
    hosts = {url.split("/")[2] for url in context.refused}
    assert hosts <= {"tile.openstreetmap.org", "a.tile.openstreetmap.org", "b.tile.openstreetmap.org", "c.tile.openstreetmap.org", "unpkg.com"}, hosts


def test_the_other_pages_open_without_an_error(page):
    for path in ("/about.html", "/privacy.html", "/conduct.html", "/contact.html", "/#/signin"):
        page.goto(path, wait_until="networkidle")
        assert page.locator("body").inner_text().strip(), path


def test_the_copy_kept_for_the_tests_is_the_library_the_page_asks_for():
    # What index.html loads from another site is what vendor/ has: a new
    # version of the map library there needs its copy here.
    html = (ROOT / "frontend" / "index.html").read_text()
    loaded = set(re.findall(r'(?:src|href)="(https://[^"]+\.(?:js|css))"', html))
    assert loaded == set(LIBRARIES)
    for path, _ in LIBRARIES.values():
        assert path.is_file() and path.stat().st_size > 1000, path
    assert "Leaflet 1.9.4" in (LIBRARIES["https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"][0]).read_text()[:200]
