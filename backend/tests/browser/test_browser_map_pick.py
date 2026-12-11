"""
A click on the map, when picking a place there, never waits for long. What is
at the point clicked comes from two lookups: the site's own index of places
names the place (GET /api/places/at, docs/place-search.md; "photon" below,
after the service asked before, whose answers it is shaped like), and
nominatim.openstreetmap.org the town when the index knows nothing there. On
2026-12-08 Photon took 13 to 45 seconds to answer, and the card on the map
said "Loading…" for as long.

Here a test decides what each of the two answers, and when. A lookup that
doesn't answer in time counts as having found nothing: the card proposes the
town, or the point's coordinates.
"""
import re

from browser_helpers import open_ride_page
from test_browser_place_search import PLACES_AT, Source

# Answers shaped like the two services', for a point in Bern.
RESTAURANT = {
    "properties": {"name": "Restaurant Harmonie", "city": "Bern", "street": "Hotelgasse", "housenumber": "3", "postcode": "3011",
                   "countrycode": "CH", "osm_key": "amenity", "osm_value": "restaurant"},
    "geometry": {"coordinates": [7.4474, 46.9480]},
}
RESTAURANT_NAME = "Restaurant Harmonie, Bern"
TOWN = {"address": {"city": "Bern"}, "display_name": "Bern, Switzerland"}
LOADING = "Loading…"
# The most a visitor waits for one lookup.
LONGEST_WAIT_MS = 5000


def _lookups(page, photon=lambda asked: {"features": [RESTAURANT]}, nominatim=lambda asked: TOWN):
    return (
        Source(page, PLACES_AT, photon),
        Source(page, "https://nominatim.openstreetmap.org/reverse**", nominatim),
    )


def _click_on_the_map(page):
    """The visitor chooses "Pick on map" under To, and clicks in the middle
    of the map, which shows a few streets of Bern."""
    page.locator("#name-ride-destination").click()
    page.locator("#suggest-ride-destination [role=option]", has_text="Pick on map").click()
    page.wait_for_function("document.body.classList.contains('map-open')")
    page.evaluate("map.setView([46.9480, 7.4474], 16, { animate: false })")
    page.locator("#map").click()


def _wait_until_asked(page, lookup, timeout_ms=5000):
    waited = 0
    while not lookup.waiting and waited < timeout_ms:
        page.wait_for_timeout(50)
        waited += 50
    assert lookup.waiting, "the lookup wasn't asked"


def _card_says(page):
    """What the card on the map says, while it waits for the place."""
    return page.locator(".pick-popup .pick-detail").first.text_content()


def _proposed(page):
    """The place the card proposes, once it has one."""
    page.wait_for_selector(".pick-popup .pick-name")
    return page.locator(".pick-popup .pick-name").text_content()


def _use_this_place(page):
    """The card's button; the page takes the place a moment after the click,
    then closes the map. What the To field then says."""
    page.locator(".pick-popup button", has_text="Use this place").click()
    page.wait_for_function("!document.body.classList.contains('map-open')")
    return page.locator("#name-ride-destination").input_value()


def _limit_ms(page):
    limit_ms = page.evaluate("PICK_LOOKUP_LIMIT_MS")
    assert limit_ms <= LONGEST_WAIT_MS
    return limit_ms


def test_the_place_clicked_is_proposed_and_can_be_used(page):
    _lookups(page)
    open_ride_page(page)
    _click_on_the_map(page)
    assert _proposed(page) == RESTAURANT_NAME
    assert _use_this_place(page) == RESTAURANT_NAME


def test_a_place_lookup_that_never_answers_gives_way_to_the_town(page):
    page.clock.install()
    photon, nominatim = _lookups(page)
    open_ride_page(page)
    photon.hold()
    _click_on_the_map(page)
    _wait_until_asked(page, photon)
    assert _card_says(page) == LOADING
    assert not nominatim.asked  # the town is only asked for once the place isn't known

    page.clock.fast_forward(_limit_ms(page))
    assert _proposed(page) == "Bern"
    assert _use_this_place(page) == "Bern"


def test_with_both_lookups_stuck_the_card_proposes_the_point_itself(page):
    page.clock.install()
    photon, nominatim = _lookups(page)
    open_ride_page(page)
    photon.hold()
    nominatim.hold()
    _click_on_the_map(page)
    _wait_until_asked(page, photon)
    page.clock.fast_forward(_limit_ms(page))
    _wait_until_asked(page, nominatim)
    assert _card_says(page) == LOADING

    page.clock.fast_forward(_limit_ms(page))
    # Its coordinates, about where the click was.
    assert re.fullmatch(r"46\.94\d\d, 7\.44\d\d", _proposed(page))


def test_a_late_answer_does_not_replace_what_the_card_proposes(page):
    page.clock.install()
    photon, nominatim = _lookups(page)
    open_ride_page(page)
    photon.hold()
    _click_on_the_map(page)
    _wait_until_asked(page, photon)
    page.clock.fast_forward(_limit_ms(page))
    assert _proposed(page) == "Bern"

    photon.release()
    page.wait_for_timeout(300)
    assert _proposed(page) == "Bern"
