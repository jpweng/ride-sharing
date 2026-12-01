"""
While public transport is still looked for, the page says so in its own
words (docs/passenger-page.md, "Searching"): the line can stand under
"Nobody is driving this way", where a bare "Searching…" read as if drives
were still being looked for.
"""
from browser_helpers import MUSTAIR, SCUOL, Search, day, open_ride_page, set_trip, transit_option

DAY = day(10)


def _answer(search, page, ending):
    """Answers the held request whose address ends so, once it has come."""
    for _ in range(100):
        for route in list(search.held):
            if route.request.url.endswith(ending):
                search.held.remove(route)
                search.release([route])
                return
        page.wait_for_timeout(50)
    raise AssertionError(f"no request to {ending} came")


def _search_with_public_transport_pending(page, lang="en"):
    search = Search(page, transit=lambda asked: transit_option(asked["requested_time"][:10]))
    open_ride_page(page, lang=lang)
    search.hold()
    set_trip(page, SCUOL, MUSTAIR, when=f"{DAY}T10:00")
    _answer(search, page, "/api/match")            # no drive
    _answer(search, page, "/api/match/combined")   # no ride for part of the way either
    page.wait_for_selector("#ride-matches .no-rides-text")
    return search


def test_under_nobody_is_driving_the_page_says_it_is_checking_public_transport(page):
    search = _search_with_public_transport_pending(page)
    assert page.locator("#ride-matches .no-rides-text").inner_text() == "Nobody is driving this way around that time yet."
    assert page.locator("#ride-transit").inner_text() == "Checking public transport…"
    assert page.locator("#ride-ask").is_visible()  # asking drivers doesn't wait for it

    _answer(search, page, "/api/match/transit")
    page.wait_for_selector("#ride-transit details")
    assert "Checking public transport" not in page.locator("#ride-results").inner_text()
    assert "3 connections · 10:33" in page.locator("#ride-transit summary").inner_text()


def test_in_the_pages_language(page):
    _search_with_public_transport_pending(page, lang="fr")
    assert page.locator("#ride-transit").inner_text() == "Vérification des transports publics…"
