"""
Named places come from the site itself (docs/place-search.md): what a
visitor types in an address field, and the point they click on the map, are
answered by the site's own index of OpenStreetMap's places, through its two
routes, and by no other service. Until December 2026 both went to
photon.komoot.io.

The other browser tests answer these questions themselves, to decide when
and with what. Here nothing stands in between: the tests' server gets a
small index (the made-up places of test_places.py) for the time of a test.
"""
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

import pytest
from browser_helpers import open_ride_page
from test_browser_map_pick import _proposed, _use_this_place
from test_browser_place_search import PICK, Source, _lines, _type, _wait_for_line

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import places  # noqa: E402
from test_places import LINES  # noqa: E402

NOTHING_FROM_GEO_ADMIN = {"results": []}
TOWN = {"address": {"city": "Bern"}, "display_name": "Bern, Switzerland"}


@pytest.fixture
def index(places_db):
    """The server's index, for this test: built next to its place, then
    moved there, as a deploy does (places_fetch.py)."""
    places.build(LINES, str(places_db) + ".part")
    os.replace(str(places_db) + ".part", places_db)
    yield
    os.remove(places_db)


def _other_services(page):
    return (
        Source(page, "https://api3.geo.admin.ch/**", lambda asked: NOTHING_FROM_GEO_ADMIN),
        Source(page, "https://nominatim.openstreetmap.org/reverse**", lambda asked: TOWN),
    )


def test_a_named_place_typed_is_found_by_the_site_itself(page, context, index):
    _other_services(page)
    asked = []
    page.on("request", lambda request: asked.append(request.url))
    open_ride_page(page)
    field = _type(page, "Kunsthaus")
    _wait_for_line(page, "Heimplatz")
    # The better known of the two museums first.
    assert _lines(page) == ["Kunsthaus, Zürich Heimplatz, Zürich", "Kunsthaus, Glarus Glarus", PICK]
    field.press("ArrowDown")
    field.press("Enter")
    assert field.input_value() == "Kunsthaus, Zürich"
    # The words went to the site and to geo.admin.ch (towns, addresses): nowhere else.
    typed = [url for url in asked if "unsthaus" in url]
    assert typed and all("/api/places?q=" in url or url.startswith("https://api3.geo.admin.ch/") for url in typed)
    assert any("/api/places?q=Kunsthaus&limit=12&lang=en&lat=" in url for url in typed)
    assert context.refused == []


def test_the_place_clicked_on_the_map_is_named_by_the_site_itself(page, context, index):
    _, nominatim = _other_services(page)
    asked = []
    page.on("request", lambda request: asked.append(request.url))
    open_ride_page(page)
    page.locator("#name-ride-destination").click()
    page.locator("#suggest-ride-destination [role=option]", has_text=PICK).click()
    page.wait_for_function("document.body.classList.contains('map-open')")
    # A few streets of Bern, the Zytglogge's bus stop in the middle: a stop
    # is on the map, though a search doesn't find it.
    page.evaluate("map.setView([46.9480, 7.4478], 17, { animate: false })")
    page.locator("#map").click()
    assert _proposed(page) == "Zytglogge, Bern"
    assert _use_this_place(page) == "Zytglogge, Bern"
    lookups = [url for url in asked if "/api/places/at?" in url]
    # The point clicked, and what a finger covers at that zoom, in metres.
    assert len(lookups) == 1 and re.search(r"/api/places/at\?lat=46\.94\d+&lon=7\.44\d+&radius=40&lang=en$", lookups[0])
    # No other service was asked about the point: the only other requests
    # that left the page are the map's images.
    hosts = {urlparse(url).hostname for url in context.refused}
    assert nominatim.asked == [] and all(re.fullmatch(r"([abc]\.)?tile\.openstreetmap\.org", host) for host in hosts)


def test_without_an_index_the_fields_still_find_towns_and_addresses(page, context):
    # A server whose index hasn't arrived answers 503: no named places, and
    # nothing else of the list is held back or lost.
    address = {"label": "Kunsthausweg 6 <b>5000 Aarau</b>", "lat": 47.389747, "lon": 8.044359, "origin": "address", "objectclass": ""}
    Source(page, "https://api3.geo.admin.ch/**", lambda asked: {"results": [{"attrs": address}] if asked["origins"] == ["address"] else []})
    answers = []
    page.on("response", lambda response: answers.append(response.status) if "/api/places?" in response.url else None)
    open_ride_page(page)
    _type(page, "Kunsthaus")
    _wait_for_line(page, "Kunsthausweg")
    page.wait_for_function("!document.querySelector('#suggest-ride-destination').textContent.includes('Still searching')")
    assert _lines(page) == ["Kunsthausweg 6 5000 Aarau", PICK]
    assert answers and set(answers) == {503}
