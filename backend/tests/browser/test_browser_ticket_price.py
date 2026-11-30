"""
What the page says a public transport ticket costs (docs/train-fares.md):
the estimate when there is one, and where to find the price when there
isn't. Issue #94: a connection over a pass showed a third of its real price;
such a connection now comes without a price (its "fare" is null).
"""
from browser_helpers import MUSTAIR, SCUOL, Search, day, open_ride_page, ride_then_transit, set_trip, transit_option

DAY = day(10)
VEVEY = {"name": "Vevey", "lat": 46.46296, "lon": 6.84345, "kind": "poi"}
ZURICH = {"name": "Zürich HB", "lat": 47.3779, "lon": 8.5403, "kind": "poi"}


def _without_a_price(asked):
    return {**transit_option(asked["requested_time"][:10]), "fare": None}


def _open_transit(page):
    page.wait_for_selector("#ride-transit details")
    page.click("#ride-transit summary")
    return page.locator("#ride-transit details")


def test_an_estimate_is_shown_as_one(page):
    Search(page, transit=lambda asked: transit_option(asked["requested_time"][:10]))
    open_ride_page(page)
    set_trip(page, SCUOL, MUSTAIR, when=f"{DAY}T10:00")
    box = _open_transit(page)
    assert box.locator(".pt-fare").inner_text() == "Ticket, 2nd class: about CHF 22.40 (half fare about CHF 11.20)"


def test_without_an_estimate_the_page_points_to_sbb(page, context):
    Search(page, transit=_without_a_price)
    open_ride_page(page)
    set_trip(page, SCUOL, MUSTAIR, when=f"{DAY}T10:00")
    box = _open_transit(page)
    assert box.locator(".pt-fare").inner_text() == "Ticket, 2nd class: price on SBB's site"
    # No amount anywhere in the section, and each connection keeps its link.
    assert "CHF" not in box.inner_text()
    links = box.locator("a.pt-book")
    assert links.count() == 3
    with context.expect_page() as tab:
        links.first.click()
    assert tab.value.url.startswith("https://www.sbb.ch/") and f"day={DAY}" in tab.value.url


def test_that_line_is_in_the_pages_language(page):
    Search(page, transit=_without_a_price)
    open_ride_page(page, lang="fr")
    set_trip(page, SCUOL, MUSTAIR, when=f"{DAY}T10:00")
    assert _open_transit(page).locator(".pt-fare").inner_text() == "Billet 2e classe : prix sur le site des CFF"


def test_a_ride_with_public_transport_without_a_ticket_price_says_what_its_price_covers(page):
    def trips(asked):
        trip = ride_then_transit(DAY)
        trip["transit"]["fare"] = None
        del trip["transit_alone_fare"]
        return [trip]

    Search(page, combined=trips)
    open_ride_page(page)
    set_trip(page, VEVEY, ZURICH, when=f"{DAY}T16:10")
    card = page.locator("#ride-combined .match-card")
    card.wait_for()
    # No total, and nothing to compare it with: the ride's price "+ ticket",
    # which can't be taken for the whole trip's next to another card's total.
    assert card.locator(".trip-amount").inner_text() == "CHF 10.10 + ticket"
    assert card.locator(".trip-price-note").inner_text() == "the train ticket isn't included"
    assert "train alone" not in card.inner_text()

    card.click()
    train = card.locator(".combined-step").nth(2)
    assert "Ticket, 2nd class: price on SBB's site" in train.inner_text()
    assert train.locator("a.pt-book").count() == 1


def test_with_a_ticket_price_the_card_gives_the_total(page):
    Search(page, combined=lambda asked: [ride_then_transit(DAY)])
    open_ride_page(page)
    set_trip(page, VEVEY, ZURICH, when=f"{DAY}T16:10")
    card = page.locator("#ride-combined .match-card")
    card.wait_for()
    assert card.locator(".trip-amount").inner_text() == "≈ CHF 61.10"  # the seat, CHF 10.10, and the ticket, about CHF 51
    assert card.locator(".trip-price-note").inner_text() == "train alone ≈ CHF 64.00"
