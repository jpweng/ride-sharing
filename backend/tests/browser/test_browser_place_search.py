"""
The list of places under From and To never depends on one of its two
sources. The fields ask geo.admin.ch (towns, postcodes, addresses) and
photon.komoot.io (named places), both other people's servers: on 2026-11-30
Photon took 5 to 11 seconds to answer, and the list, which waited for both,
showed nothing but "Pick on map" in the meantime.

Here a test decides what each source answers, and when: late, never, with an
error. The list shows what the other one found.
"""
import json
from urllib.parse import parse_qs, urlparse

import pytest
from browser_helpers import open_ride_page

# Answers shaped like the two services', for the word "Kunsthaus".
ADDRESS = {"label": "Kunsthausweg 6 <b>5000 Aarau</b>", "lat": 47.389747, "lon": 8.044359, "origin": "address", "objectclass": ""}
MUSEUM = {
    "properties": {"name": "Kunsthaus Zürich", "city": "Zürich", "street": "Heimplatz", "housenumber": "1", "postcode": "8001",
                   "countrycode": "CH", "osm_key": "tourism"},
    "geometry": {"coordinates": [8.5481, 47.3703]},
}
ADDRESS_LINE = "Kunsthausweg 6 5000 Aarau"
MUSEUM_LINE = "Kunsthaus Zürich, Zürich Heimplatz 1, 8001 Zürich"
SEARCHING = "Still searching…"
NOTHING = "Nothing found for these words Try a street, a town or a station."
PICK = "Pick on map"


class Source:
    """One of the two place searches, answered here. `answer` is what it
    finds for the words asked, "fail" refuses the request, "error" answers
    with a server error; while held, its requests wait as with a slow server."""

    def __init__(self, page, pattern, answer):
        self.answer = answer
        self.held = False
        self.waiting = []
        self.asked = []
        page.route(pattern, self._handle)

    def _handle(self, route):
        self.asked.append(parse_qs(urlparse(route.request.url).query))
        if self.held:
            self.waiting.append(route)
        else:
            self._reply(route)

    def _reply(self, route):
        if self.answer == "fail":
            return route.abort()
        if self.answer == "error":
            return route.fulfill(status=503, body="unavailable")
        asked = parse_qs(urlparse(route.request.url).query)
        route.fulfill(content_type="application/json", body=json.dumps(self.answer(asked)), headers={"Access-Control-Allow-Origin": "*"})

    def hold(self):
        self.held = True

    def release(self):
        self.held = False
        waiting, self.waiting = self.waiting, []
        for route in waiting:
            self._reply(route)


def _geo_admin_found(asked):
    """The address, for a search of addresses that names it."""
    named = asked["searchText"][0].lower().startswith("kunsth")
    return {"results": [{"attrs": ADDRESS}] if named and asked["origins"] == ["address"] else []}


def _photon_found(asked):
    return {"features": [MUSEUM] if asked["q"][0].lower().startswith("kunsth") else []}


def _sources(page, geo_admin=_geo_admin_found, photon=_photon_found):
    return (
        Source(page, "https://api3.geo.admin.ch/**", geo_admin),
        Source(page, "https://photon.komoot.io/api/**", photon),
    )


def _type(page, words="Kunsthaus"):
    field = page.locator("#name-ride-destination")
    field.click()
    field.press_sequentially(words)
    return field


def _lines(page):
    """The lines of the list under To, as read."""
    return [" ".join(text.split()) for text in page.locator("#suggest-ride-destination [role=option]").all_text_contents()]


def _wait_for_line(page, text):
    page.wait_for_selector(f"#suggest-ride-destination [role=option]:has-text('{text}')")


def _wait_until_gone(page, text):
    page.wait_for_selector(f"#suggest-ride-destination [role=option]:has-text('{text}')", state="detached")


def test_both_sources_in_time_show_one_list(page):
    _sources(page)
    open_ride_page(page)
    _type(page)
    _wait_for_line(page, "Kunsthausweg")
    # Named places before addresses, and nothing left to wait for.
    assert _lines(page) == [MUSEUM_LINE, ADDRESS_LINE, PICK]


def test_a_slow_source_does_not_hold_the_list_back(page):
    geo_admin, photon = _sources(page)
    open_ride_page(page)
    photon.hold()
    field = _type(page)

    # What geo.admin.ch found shows, and the list says more may come.
    _wait_for_line(page, "Kunsthausweg")
    assert _lines(page) == [ADDRESS_LINE, SEARCHING, PICK]
    assert photon.waiting  # it was asked, and hasn't answered
    field.press("ArrowDown")

    # Its answer comes after: its place is added under what is shown, which
    # stays where it is, with the line that was highlighted.
    photon.release()
    _wait_for_line(page, "Heimplatz")
    assert _lines(page) == [ADDRESS_LINE, MUSEUM_LINE, PICK]
    active = page.locator("#suggest-ride-destination [role=option][aria-selected=true]")
    assert active.count() == 1 and " ".join(active.text_content().split()) == ADDRESS_LINE
    field.press("Enter")
    assert field.input_value() == ADDRESS_LINE


def test_a_place_can_be_chosen_while_a_source_is_still_awaited(page):
    geo_admin, photon = _sources(page)
    open_ride_page(page)
    photon.hold()
    field = _type(page)
    _wait_for_line(page, "Kunsthausweg")
    field.press("ArrowDown")
    field.press("Enter")
    assert field.input_value() == ADDRESS_LINE
    # The late answer doesn't open the list again.
    photon.release()
    page.wait_for_timeout(300)
    assert _lines(page) == []
    assert field.input_value() == ADDRESS_LINE


def test_the_other_way_round_named_places_show_without_the_addresses(page):
    geo_admin, photon = _sources(page)
    open_ride_page(page)
    geo_admin.hold()
    _type(page)
    _wait_for_line(page, "Heimplatz")
    assert _lines(page) == [MUSEUM_LINE, SEARCHING, PICK]
    geo_admin.release()
    _wait_for_line(page, "Kunsthausweg")
    assert _lines(page) == [MUSEUM_LINE, ADDRESS_LINE, PICK]


@pytest.mark.parametrize("failure", ["fail", "error"])
def test_a_source_that_is_down_leaves_the_other_ones_places(page, failure):
    _sources(page, photon=failure)
    open_ride_page(page)
    _type(page)
    _wait_for_line(page, "Kunsthausweg")
    assert _lines(page) == [ADDRESS_LINE, PICK]

    page.unroute_all()
    _sources(page, geo_admin=failure)
    field = page.locator("#name-ride-destination")
    field.fill("")
    field.press_sequentially("Kunsthaus")
    _wait_for_line(page, "Heimplatz")
    assert _lines(page) == [MUSEUM_LINE, PICK]


@pytest.mark.parametrize("failure", ["fail", "error"])
def test_with_both_sources_down_the_list_says_nothing_was_found(page, failure):
    _sources(page, geo_admin=failure, photon=failure)
    open_ride_page(page)
    _type(page)
    _wait_for_line(page, "Nothing found")
    assert _lines(page) == [NOTHING, PICK]


def test_a_source_that_never_answers_is_given_up_on(page):
    page.clock.install()
    geo_admin, photon = _sources(page)
    open_ride_page(page)
    geo_admin.hold()
    photon.hold()
    _type(page)
    # Nothing found yet: the list says it is searching, not just "Pick on map".
    _wait_for_line(page, "Still searching")
    assert _lines(page) == [SEARCHING, PICK]
    limit_ms = page.evaluate("PLACE_SEARCH_LIMIT_MS")
    assert limit_ms <= 10_000
    page.clock.fast_forward(limit_ms)
    _wait_for_line(page, "Nothing found")
    assert _lines(page) == [NOTHING, PICK]


def test_a_new_word_drops_the_late_answer_to_the_one_before(page):
    geo_admin, photon = _sources(page)
    open_ride_page(page)
    photon.hold()
    field = _type(page)
    _wait_for_line(page, "Kunsthausweg")
    # Other words, which name nothing here; then the answer about the first ones arrives.
    field.fill("")
    field.press_sequentially("Bahnhof")
    page.wait_for_function("document.querySelector('#suggest-ride-destination [role=option]')?.textContent.includes('Still searching')")
    photon.release()
    _wait_for_line(page, "Nothing found")
    assert _lines(page) == [NOTHING, PICK]
