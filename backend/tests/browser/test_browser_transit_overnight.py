"""
A connection that arrives on another Swiss day than it left says which day
(Binn -> Soglio: "16:23 -> 07:37" is Saturday's morning); one that arrives
the same day shows the clock alone.
"""
from browser_helpers import MUSTAIR, SCUOL, Search, day, open_ride_page, set_trip, transit_option

DAY = day(10)


def _next_day(iso_day):
    from datetime import date, timedelta
    return (date.fromisoformat(iso_day) + timedelta(days=1)).isoformat()


def _option(asked):
    option = transit_option(asked["requested_time"][:10])
    d, n = DAY, _next_day(DAY)
    rows = [("12:45", d, "21:32", d), ("16:23", d, "07:37", n), ("18:23", d, "08:37", n)]
    for conn, (dep, dd, arr, ad) in zip(option["connections"], rows):
        conn["departure"] = f"{dd}T{dep}:00+0100"
        conn["arrival"] = f"{ad}T{arr}:00+0100"
    return option


def test_overnight_connections_show_the_arrival_day_and_the_same_day_one_does_not(page):
    Search(page, transit=_option)
    open_ride_page(page)
    set_trip(page, SCUOL, MUSTAIR, when=f"{DAY}T10:00")
    page.wait_for_selector("#ride-transit details")
    page.locator("#ride-transit summary").click()
    rows = [r.strip() for r in page.locator("#ride-transit .pt-clock").all_inner_texts()]
    assert len(rows) == 3
    assert rows[0] == "12:45 → 21:32"
    for row, clock in zip(rows[1:], ["07:37", "08:37"]):
        assert clock in row and "(" in row, row
    assert rows[1].startswith("16:23 → 07:37 (")


# --- The cards of drives and of rides with public transport --------------------------
import re  # noqa: E402

import pytest  # noqa: E402
from browser_helpers import drive_with_walks, ride_then_transit  # noqa: E402

NEXT = _next_day(DAY)
ENGLISH_DAY = re.compile(r"^\((Mon|Tue|Wed|Thu|Fri|Sat|Sun),? \d{1,2} [A-Z][a-z]{2}\)$")
FRENCH_DAY = re.compile(r"^\((lun|mar|mer|jeu|ven|sam|dim)\.? \d{1,2} \S+\)$")
VEVEY = {"name": "Vevey", "lat": 46.46296, "lon": 6.84345, "kind": "poi"}
ZURICH = {"name": "Zürich HB", "lat": 47.3779, "lon": 8.5403, "kind": "poi"}


def _night_ride_then_transit(asked=None):
    """A walk at 21:55, the car from 22:15 to 22:55, the last train at 23:14: there at 06:58 the next morning."""
    trip = ride_then_transit(DAY)
    trip["pickup"]["time"], trip["dropoff"]["time"] = f"{DAY}T22:15", f"{DAY}T22:55"
    trip["transit"]["connection"].update(departure=f"{DAY}T23:14:00+0100", arrival=f"{NEXT}T06:58:00+0100")
    trip.update(starts=f"{DAY}T21:55", arrives=f"{NEXT}T06:58", total_min=543, departure_time=f"{DAY}T22:00")
    return [trip]


def _late_drive(asked=None):
    """Picked up at 23:40 and dropped at 00:30, eight minutes on foot from the destination."""
    match = drive_with_walks(DAY, "23:20", "23:40", "23:50", "23:58")
    match["dropoff"]["time"] = f"{NEXT}T00:30"
    match.update(arrives=f"{NEXT}T00:38", total_min=78)
    return [match]


def _fits_the_screen(page):
    return page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth")


@pytest.mark.parametrize("timezone", ["Europe/Zurich", "America/Los_Angeles"])
def test_a_ride_with_public_transport_that_ends_the_next_morning_says_which_day(page, timezone):
    Search(page, combined=_night_ride_then_transit)
    open_ride_page(page)
    set_trip(page, VEVEY, ZURICH, when=f"{DAY}T21:50")
    card = page.locator("#ride-combined .match-card").first
    card.wait_for()
    assert card.locator(".trip-times").inner_text() == "21:55 → 06:58"
    day = card.locator(".trip-line .trip-day").inner_text()
    assert ENGLISH_DAY.match(day) and f" {int(NEXT[8:])} " in day, day

    card.click()
    steps = card.locator(".combined-step")
    assert [steps.nth(i).locator(".combined-time").inner_text().split("\n")[0].strip() for i in range(3)] == [
        "21:55 → 22:15", "22:15 → 22:55", "23:14 → 06:58",
    ]
    # Only the step that goes over midnight says the day, the same one.
    assert [steps.nth(i).locator(".arrival-day").count() for i in range(3)] == [0, 0, 1]
    assert steps.nth(2).locator(".arrival-day").inner_text() == day


def test_a_drive_that_ends_after_midnight_says_which_day(page):
    Search(page, drives=_late_drive)
    open_ride_page(page)
    set_trip(page, VEVEY, ZURICH, when=f"{DAY}T23:15")
    card = page.locator("#ride-matches .match-card").first
    card.wait_for()
    assert card.locator(".trip-times").inner_text() == "23:20 → 00:38"
    assert ENGLISH_DAY.match(card.locator(".trip-line .trip-day").inner_text())
    card.click()
    steps = card.locator(".combined-step")
    # On foot before midnight; the car over it; the last walk wholly on the next day.
    assert [steps.nth(i).locator(".arrival-day").count() for i in range(3)] == [0, 1, 0]


def test_a_trip_within_the_day_says_no_day(page):
    Search(page, combined=lambda asked: [ride_then_transit(DAY)],
           drives=lambda asked: [drive_with_walks(DAY, "15:55", "16:15", "17:05", "17:13")])
    open_ride_page(page)
    set_trip(page, VEVEY, ZURICH, when=f"{DAY}T16:10")
    page.locator("#ride-combined .match-card").first.wait_for()
    for card in page.locator(".match-card").all():
        card.click()
    assert page.locator(".trip-day").count() == 0 and page.locator(".arrival-day").count() == 0


def test_the_day_is_in_the_pages_language_and_fits_a_phone(page):
    page.set_viewport_size({"width": 337, "height": 700})
    Search(page, combined=_night_ride_then_transit, drives=_late_drive, transit=_option)
    open_ride_page(page, lang="fr")
    set_trip(page, VEVEY, ZURICH, when=f"{DAY}T21:50")
    page.locator("#ride-combined .match-card").first.wait_for()
    days = page.locator(".trip-line .trip-day").all_inner_texts()
    assert len(days) == 2 and all(FRENCH_DAY.match(day) for day in days), days
    page.wait_for_selector("#ride-transit details")
    page.locator("#ride-transit summary").click()
    for card in page.locator(".match-card").all():
        card.click()
    rows = page.locator("#ride-transit .pt-clock").all_inner_texts()
    assert FRENCH_DAY.match(rows[1].split(" ", 3)[3]), rows
    # The longer first lines and rows don't make the page wider than the screen.
    assert _fits_the_screen(page)
