"""
The From and To fields by keyboard (issue #69): each is a combobox whose
list of places a screen reader can follow, the highlighted place named with
its address, and Enter chooses the place that is named.
"""
import json

from browser_helpers import Search, open_ride_page
from test_browser_place_search import PLACES_SEARCH

PLACES = {
    "St. Gallen": [
        {"name": "St. Gallen", "city": "St. Gallen", "street": "Bahnhofplatz", "postcode": "9000", "lat": 47.4233, "lon": 9.3694},
        {"name": "St. Gallen Marktplatz", "city": "St. Gallen", "street": "Marktplatz", "postcode": "9000", "lat": 47.4255, "lon": 9.3767},
    ],
    "Zürich HB": [
        {"name": "Zürich HB", "city": "Zürich", "street": "Walchebrücke", "postcode": "8006", "lat": 47.3797, "lon": 8.5425},
        {"name": "Zürich HB SZU", "city": "Zürich", "street": "Bahnhofplatz", "postcode": "8001", "lat": 47.3771, "lon": 8.5395},
    ],
}


def _place_search(page):
    """The two place searches the fields ask, answered here: named places
    from the site's index (shaped like Photon's answers), nothing from
    geo.admin.ch."""
    def photon(route):
        query = route.request.url.split("q=")[1].split("&")[0].replace("%20", " ").replace("%C3%BC", "ü")
        features = [
            {"properties": {"name": p["name"], "city": p["city"], "street": p["street"], "postcode": p["postcode"],
                            "countrycode": "CH", "osm_key": "railway"},
             "geometry": {"coordinates": [p["lon"], p["lat"]]}}
            for p in PLACES.get(query, [])
        ]
        route.fulfill(content_type="application/json", body=json.dumps({"features": features}))

    page.route(PLACES_SEARCH, photon)
    page.route("https://api3.geo.admin.ch/**", lambda route: route.fulfill(content_type="application/json", body='{"results": []}'))


def _active_option(page, field):
    """The option the field names as the one Enter would choose: its text
    and whether it is the selected one, or None."""
    return page.evaluate(
        """(field) => {
          const input = document.getElementById(field);
          const option = document.getElementById(input.getAttribute("aria-activedescendant") || "-");
          return option && { text: option.textContent, role: option.getAttribute("role"), selected: option.getAttribute("aria-selected"),
            inList: option.parentElement.id === input.getAttribute("aria-controls") && option.parentElement.getAttribute("role") === "listbox" };
        }""",
        field,
    )


def test_the_highlighted_place_is_named_and_enter_chooses_it(page):
    _place_search(page)
    search = Search(page)
    open_ride_page(page)

    origin = page.locator("#name-ride-origin")
    assert origin.get_attribute("role") == "combobox" and origin.get_attribute("aria-expanded") == "false"
    origin.click()
    origin.press_sequentially("St. Gallen")
    page.wait_for_selector("#suggest-ride-origin [role=option]:has-text('Bahnhofplatz')")
    assert origin.get_attribute("aria-expanded") == "true"
    assert _active_option(page, "name-ride-origin") is None  # nothing highlighted yet

    origin.press("ArrowDown")
    assert _active_option(page, "name-ride-origin") == {
        "text": "St. Gallen Bahnhofplatz, 9000 St. Gallen", "role": "option", "selected": "true", "inList": True,
    }
    origin.press("ArrowDown")
    assert _active_option(page, "name-ride-origin")["text"] == "St. Gallen Marktplatz, St. Gallen Marktplatz, 9000 St. Gallen"
    origin.press("ArrowUp")
    origin.press("Enter")
    assert origin.input_value() == "St. Gallen"
    assert origin.get_attribute("aria-expanded") == "false" and origin.get_attribute("aria-activedescendant") is None

    destination = page.locator("#name-ride-destination")
    destination.click()
    destination.press_sequentially("Zürich HB")
    page.wait_for_selector("#suggest-ride-destination [role=option]:has-text('Walchebrücke')")
    destination.press("ArrowDown")
    assert _active_option(page, "name-ride-destination")["text"] == "Zürich HB, Zürich Walchebrücke, 8006 Zürich"
    # Escape closes the list and names no option any more.
    destination.press("Escape")
    assert destination.get_attribute("aria-expanded") == "false" and destination.get_attribute("aria-activedescendant") is None
    assert search.asked == []  # one end only: no search yet

    # Typed again, the list is back, and Enter chooses what is highlighted.
    destination.fill("")
    destination.press_sequentially("Zürich HB")
    page.wait_for_selector("#suggest-ride-destination [role=option]:has-text('Walchebrücke')")
    destination.press("ArrowDown")
    destination.press("Enter")
    # Both ends chosen: that Enter chose the place, and started no search.
    assert destination.input_value() == "Zürich HB, Zürich"
    page.wait_for_timeout(300)
    assert search.asked == []
    # Enter again, with nothing highlighted, is the Search button: for the places that were named.
    destination.press("Enter")
    page.wait_for_selector("#ride-results:not([hidden])")
    page.wait_for_function("lastResults !== null")
    path, asked = search.asked[0]
    assert (asked["origin"]["name"], asked["origin"]["lat"]) == ("St. Gallen", 47.4233)
    assert (asked["destination"]["name"], asked["destination"]["lat"]) == ("Zürich HB, Zürich", 47.3797)
