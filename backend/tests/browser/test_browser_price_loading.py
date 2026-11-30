"""
A ticket's price that the server is still asking for (docs/train-fares.md,
"A price that is still loading"): the card says that the price is loading,
asks the server for it, and shows it when it arrives, without a new search.
Before, the price arrived for the next search only, and a trip showed "CHF
3.50", then "≈ CHF 102", then "≈ CHF 123" over three searches.
"""
import json

from browser_helpers import MUSTAIR, SCUOL, Search, day, open_ride_page, press_search, ride_then_transit, set_trip, transit_option

DAY = day(10)
KEY = "0123456789abcdef0123"
LOADING = "Loading the price…"
REAL = {"full_chf": 60.0, "half_chf": 30.0, "approximate": True, "source": "ojp", "tariff_km": None}


class Prices:
    """GET /api/fares/{key}, answered here: `answers` in turn (the last one
    again after that), each {"known", "fare", "pending"}. While held, the
    requests wait, as while the server waits for the price service."""

    def __init__(self, page, *answers, held=True):
        self.answers, self.asked, self.waiting, self.held = list(answers), [], [], held
        page.route("**/api/fares/*", self._handle)

    def _handle(self, route):
        self.asked.append(route.request.url.rsplit("/", 1)[1])
        if self.held:
            self.waiting.append(route)
        else:
            self._answer(route)

    def _answer(self, route):
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        route.fulfill(content_type="application/json", body=json.dumps(answer))

    def release(self):
        self.held = False
        waiting, self.waiting = self.waiting, []
        for route in waiting:
            self._answer(route)

    def wait_until_asked(self, page, count=1):
        for _ in range(100):
            if len(self.asked) >= count:
                return
            page.wait_for_timeout(50)
        raise AssertionError(f"asked {len(self.asked)} times, not {count}")


def _priced(fare):
    return {"known": True, "fare": fare, "pending": False}


def _trip(pending=KEY, drive_id=2, fare="estimate"):
    """A ride then public transport whose ticket price is still asked for.
    Meanwhile the search gives the distance tariff (CHF 51.00), or nothing."""
    trip = ride_then_transit(DAY, drive_id)
    trip["transit"]["fare_pending"] = pending
    if fare is None:
        trip["transit"]["fare"] = None
    del trip["transit_alone_fare"]
    return trip


def _card(page, nth=0):
    card = page.locator("#ride-combined .match-card").nth(nth)
    card.wait_for()
    return card


def _price(card):
    return " | ".join(card.locator(".trip-price").inner_text().split("\n"))


def test_a_card_says_its_price_is_loading_then_shows_it(page):
    prices = Prices(page, _priced(REAL))
    Search(page, combined=lambda asked: [_trip()])
    open_ride_page(page)
    set_trip(page, SCUOL, MUSTAIR, when=f"{DAY}T16:10")
    card = _card(page)
    # No figure that would be another in a moment: not the ride plus the tariff's CHF 51.00.
    assert _price(card) == LOADING
    assert card.locator(".trip-price .fare-spinner").count() == 1
    card.click()  # opened while the price loads
    train = card.locator(".combined-step").nth(2)
    assert LOADING in train.inner_text() and "CHF" not in train.locator(".leg-fare").inner_text()
    prices.wait_until_asked(page)
    assert prices.asked == [KEY]

    prices.release()
    card.locator(".trip-amount:has-text('CHF')").wait_for()
    # The ride's CHF 10.10 and the ticket's CHF 60.00.
    assert _price(card) == "≈ CHF 70.10 | ride CHF 10.10 + train ≈ CHF 60.00"
    assert train.locator(".leg-fare").inner_text() == "Ticket, 2nd class: about CHF 60.00 (half fare about CHF 30.00)"
    assert page.locator(".fare-spinner").count() == 0
    # The card is as it was: still open, with its link to the tickets.
    assert card.locator(".match-details").is_visible() and train.locator("a.pt-book").count() == 1
    assert prices.asked == [KEY]


def test_public_transport_alone_loads_its_price_too(page):
    def option(asked):
        found = transit_option(DAY)
        found["fare_pending"] = KEY
        return found

    prices = Prices(page, _priced(REAL))
    Search(page, transit=option)
    open_ride_page(page)
    set_trip(page, SCUOL, MUSTAIR, when=f"{DAY}T10:00")
    page.wait_for_selector("#ride-transit details")
    page.click("#ride-transit summary")
    fare = page.locator("#ride-transit .pt-fare")
    assert fare.inner_text() == LOADING

    prices.wait_until_asked(page)
    prices.release()
    page.wait_for_selector("#ride-transit .pt-fare:has-text('CHF 60.00')")
    assert page.locator("#ride-transit details").get_attribute("open") is not None  # still open
    assert page.locator("#ride-transit a.pt-book").count() == 3


def test_two_trips_with_the_same_leg_ask_once(page):
    prices = Prices(page, _priced(REAL))
    Search(page, combined=lambda asked: [_trip(drive_id=2), _trip(drive_id=3)])
    open_ride_page(page)
    set_trip(page, SCUOL, MUSTAIR, when=f"{DAY}T16:10")
    _card(page, 1)
    prices.wait_until_asked(page)
    prices.release()
    for nth in (0, 1):
        _card(page, nth).locator(".trip-amount:has-text('CHF 70.10')").wait_for()
    assert prices.asked == [KEY]


def test_a_service_that_stays_silent_ends_the_wait(page):
    # The server waited twice without an answer from the service: the card
    # shows what there is without it, here the distance tariff.
    estimate = _trip()["transit"]["fare"]
    prices = Prices(page, {"known": True, "fare": estimate, "pending": True}, held=False)
    Search(page, combined=lambda asked: [_trip()])
    open_ride_page(page)
    set_trip(page, SCUOL, MUSTAIR, when=f"{DAY}T16:10")
    card = _card(page)
    card.locator(".trip-amount:has-text('CHF')").wait_for()
    assert _price(card) == "≈ CHF 61.10 | ride CHF 10.10 + train ≈ CHF 51.00"
    assert prices.asked == [KEY, KEY] and page.locator(".fare-spinner").count() == 0
    page.wait_for_timeout(300)
    assert len(prices.asked) == 2  # and it isn't asked for again


def test_without_any_price_the_card_says_the_ticket_is_not_included(page):
    # A mountain line the service has no ticket for: loading ends on "+ ticket".
    prices = Prices(page, _priced(None), held=False)
    Search(page, combined=lambda asked: [_trip(fare=None)])
    open_ride_page(page)
    set_trip(page, SCUOL, MUSTAIR, when=f"{DAY}T16:10")
    card = _card(page)
    card.locator(".trip-amount:has-text('CHF')").wait_for()
    assert _price(card) == "CHF 10.10 + ticket | the train ticket isn't included"
    assert prices.asked == [KEY]


def test_a_key_the_server_forgot_or_a_server_that_fails_keeps_what_the_search_gave(page):
    Prices(page, {"known": False, "fare": None, "pending": False}, held=False)
    Search(page, combined=lambda asked: [_trip()])
    open_ride_page(page)
    set_trip(page, SCUOL, MUSTAIR, when=f"{DAY}T16:10")
    card = _card(page)
    card.locator(".trip-amount:has-text('CHF')").wait_for()
    assert _price(card) == "≈ CHF 61.10 | ride CHF 10.10 + train ≈ CHF 51.00"

    page.unroute_all()
    page.route("**/api/fares/*", lambda route: route.fulfill(status=500, body="down"))
    Search(page, combined=lambda asked: [_trip()])
    press_search(page)
    card = _card(page)
    card.locator(".trip-amount:has-text('CHF')").wait_for()
    assert _price(card) == "≈ CHF 61.10 | ride CHF 10.10 + train ≈ CHF 51.00"


def test_a_price_that_arrives_after_another_search_is_not_shown_over_it(page):
    prices = Prices(page, _priced(REAL))
    search = Search(page, combined=lambda asked: [_trip()])
    open_ride_page(page)
    set_trip(page, SCUOL, MUSTAIR, when=f"{DAY}T16:10")
    _card(page)
    prices.wait_until_asked(page)

    # Another time, another search, whose trip has its price: then the first search's price arrives.
    page.unroute("**/api/match/combined")
    search = Search(page, combined=lambda asked: [ride_then_transit(DAY)])
    page.select_option("#ride-hour", "15")
    press_search(page)
    card = _card(page)
    card.locator(".trip-amount:has-text('CHF 61.10')").wait_for()
    prices.release()
    page.wait_for_timeout(300)
    assert _price(card) == "≈ CHF 61.10 | train alone ≈ CHF 64.00"
    assert page.locator(".fare-spinner").count() == 0


def test_a_price_that_is_known_shows_at_once_and_nothing_is_asked(page):
    prices = Prices(page, _priced(REAL), held=False)
    Search(page, combined=lambda asked: [ride_then_transit(DAY)], transit=lambda asked: transit_option(DAY))
    open_ride_page(page)
    set_trip(page, SCUOL, MUSTAIR, when=f"{DAY}T16:10")
    card = _card(page)
    assert _price(card) == "≈ CHF 61.10 | train alone ≈ CHF 64.00"
    page.wait_for_selector("#ride-transit details")
    page.wait_for_timeout(300)
    assert prices.asked == [] and page.locator(".fare-spinner").count() == 0


def test_what_the_train_alone_costs_loads_under_the_total(page):
    # The comparison under a card's total is the price of public transport
    # for the whole trip: while it loads, the card says what its total is made of.
    def trips(asked):
        trip = ride_then_transit(DAY)
        trip["transit_alone_pending"] = KEY
        return [trip]

    prices = Prices(page, _priced({**REAL, "full_chf": 75.0, "half_chf": 37.5}))
    Search(page, combined=trips)
    open_ride_page(page)
    set_trip(page, SCUOL, MUSTAIR, when=f"{DAY}T16:10")
    card = _card(page)
    assert _price(card) == "≈ CHF 61.10 | ride CHF 10.10 + train ≈ CHF 51.00"
    prices.wait_until_asked(page)
    prices.release()
    card.locator(".trip-price-note:has-text('train alone')").wait_for()
    assert _price(card) == "≈ CHF 61.10 | train alone ≈ CHF 75.00"
