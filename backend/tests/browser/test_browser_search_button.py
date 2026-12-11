"""
A search starts when the visitor asks for one: the Search button, or Enter
in the form (docs/passenger-page.md, "Searching"). Filling the form in
starts none: every search asks the roads and the timetable, and a place,
the date, the hour and the minutes would each be one.
"""
from browser_helpers import MUSTAIR, SCUOL, Search, day, open_ride_page, press_search, set_trip, transit_option
from test_browser_place_search import PLACES_SEARCH

DAY = day(10)


def _search(page):
    return Search(page, transit=lambda asked: transit_option(asked["requested_time"][:10]))


def _searches(search):
    """What each search asked for: its day and time, and the requests it made."""
    return [asked["requested_time"][:16] for path, asked in search.asked if path == "match"]


def _results_shown(page):
    page.wait_for_selector("#ride-transit details")


def test_filling_the_form_in_starts_no_search_and_the_button_starts_one(page):
    search = _search(page)
    open_ride_page(page)
    button = page.locator("#ride-search")
    assert button.is_visible() and button.inner_text() == "Search"

    set_trip(page, SCUOL, MUSTAIR, search=False)
    # Both ends are set: the time shows, to be chosen before the search.
    page.wait_for_selector("#ride-when:not([hidden])")
    page.fill("#ride-date", DAY)
    page.select_option("#ride-hour", "10")
    page.select_option("#ride-minute", "30")
    page.select_option("#ride-time-kind", "arrive")
    page.click("#ride-swap")
    page.wait_for_timeout(700)
    assert search.asked == []
    assert page.locator("#ride-results").is_hidden()

    button.click()
    _results_shown(page)
    # One search, of three requests, for what the form says.
    assert _searches(search) == [f"{DAY}T10:30"]
    assert sorted(path for path, asked in search.asked) == ["match", "match/combined", "match/transit"]
    asked = search.asked[0][1]
    assert (asked["origin"]["name"], asked["destination"]["name"], asked["time_kind"]) == (MUSTAIR["name"], SCUOL["name"], "arrive")


def test_enter_in_the_form_is_the_search_button(page):
    search = _search(page)
    open_ride_page(page)
    set_trip(page, SCUOL, MUSTAIR, when=f"{DAY}T10:00", search=False)

    page.locator("#name-ride-destination").press("Enter")
    _results_shown(page)
    assert _searches(search) == [f"{DAY}T10:00"]
    # Out of the field: its list is closed, a phone's keyboard gone.
    assert page.evaluate("document.activeElement.id") != "name-ride-destination"
    assert page.locator("#suggest-ride-destination li").count() == 0

    # In the time too. A key held down is one search.
    page.select_option("#ride-hour", "11")
    assert page.locator("#ride-results").is_hidden()
    page.locator("#ride-hour").focus()
    page.keyboard.down("Enter")
    page.keyboard.down("Enter")  # the key repeating
    page.keyboard.up("Enter")
    _results_shown(page)
    assert _searches(search) == [f"{DAY}T10:00", f"{DAY}T11:00"]


def test_a_change_takes_the_results_away_and_waits_for_the_button(page):
    search = _search(page)
    open_ride_page(page)
    set_trip(page, SCUOL, MUSTAIR, when=f"{DAY}T10:00")
    _results_shown(page)

    # The hour, then the minutes: no search for either.
    page.select_option("#ride-hour", "14")
    assert page.locator("#ride-results").is_hidden()
    page.select_option("#ride-minute", "15")
    page.wait_for_timeout(700)
    assert _searches(search) == [f"{DAY}T10:00"]
    # The sentence that introduces the service doesn't come back between two searches.
    assert page.locator(".ride-pitch").is_hidden()

    press_search(page)
    _results_shown(page)
    assert _searches(search) == [f"{DAY}T10:00", f"{DAY}T14:15"]


def test_without_a_destination_the_page_says_so_and_asks_nothing(page):
    search = _search(page)
    open_ride_page(page)
    press_search(page)
    assert page.locator("#ride-status").inner_text() == "Choose where you're leaving from."
    assert page.evaluate("document.activeElement.id") == "name-ride-origin"

    page.evaluate("([p]) => { document.getElementById('name-ride-origin').value = p.name; setPointCoords('ride-origin', p.lat, p.lon, p.name, p.kind); }", [SCUOL])
    press_search(page)
    assert page.locator("#ride-status").inner_text() == "Choose where you're going."
    assert page.evaluate("document.activeElement.id") == "name-ride-destination"
    page.wait_for_timeout(300)
    assert search.asked == []


def test_words_typed_without_choosing_a_place_are_not_searched(page):
    search = _search(page)
    page.route(PLACES_SEARCH, lambda route: route.fulfill(content_type="application/json", body='{"features": []}'))
    page.route("https://api3.geo.admin.ch/**", lambda route: route.fulfill(content_type="application/json", body='{"results": []}'))
    open_ride_page(page)
    set_trip(page, SCUOL, MUSTAIR, when=f"{DAY}T10:00")
    _results_shown(page)

    # Other words in To, then Enter without choosing a place: the search
    # would be for the place chosen before.
    destination = page.locator("#name-ride-destination")
    destination.click()
    destination.fill("")
    destination.press_sequentially("Zernez")
    destination.press("Enter")
    assert page.locator("#ride-status").inner_text() == "Choose where you're going."
    page.wait_for_timeout(300)
    assert _searches(search) == [f"{DAY}T10:00"]


def test_a_reloaded_page_comes_back_with_its_search(page):
    search = _search(page)
    open_ride_page(page)
    set_trip(page, SCUOL, MUSTAIR, when=f"{DAY}T10:00")
    _results_shown(page)

    # The search the visitor asked for, once: not one more for each field restored.
    search.asked.clear()
    page.reload(wait_until="networkidle")
    _results_shown(page)
    assert page.input_value("#name-ride-destination") == MUSTAIR["name"]
    assert _searches(search) == [f"{DAY}T10:00"]
