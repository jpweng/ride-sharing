"""
A trip that starts on another day than the one searched says which
(docs/passenger-page.md): a search late in the evening finds drives after
midnight and the first train of the morning, whose times alone read as
tonight's. The day it ends on, when that is yet another, stays after its
times (test_browser_transit_overnight.py, issue #118).
"""
import re
from datetime import date, timedelta

import pytest
from browser_helpers import Search, day, drive, open_ride_page, ride_then_transit, set_trip, transit_option

DAY = day(10)
NEXT = (date.fromisoformat(DAY) + timedelta(days=1)).isoformat()
AFTER = (date.fromisoformat(DAY) + timedelta(days=2)).isoformat()
ENGLISH_DAY = re.compile(r"^(Mon|Tue|Wed|Thu|Fri|Sat|Sun),? \d{1,2} [A-Z][a-z]{2}$")
FRENCH_DAY = re.compile(r"^(lun|mar|mer|jeu|ven|sam|dim)\.? \d{1,2} \S+$")
VEVEY = {"name": "Vevey", "lat": 46.46296, "lon": 6.84345, "kind": "poi"}
ZURICH = {"name": "Zürich HB", "lat": 47.3779, "lon": 8.5403, "kind": "poi"}


def _says(label, iso_day, pattern=ENGLISH_DAY):
    """Whether a label is a day in words, and that day."""
    return bool(pattern.match(label)) and f" {int(iso_day[8:])} " in f" {label} "


def _cards(page, section):
    page.wait_for_selector(f"#{section} .match-card")
    return page.evaluate(
        """(section) => [...document.querySelectorAll(`#${section} .match-card`)].map((card) => [
          (card.querySelector(".trip-start-day") || { textContent: "" }).textContent,
          card.querySelector(".trip-times").textContent,
          (card.querySelector(".trip-day") || { textContent: "" }).textContent,
        ])""",
        section,
    )


def _morning_connections(asked):
    """The first connections of the next morning: nothing runs any more tonight."""
    return transit_option(NEXT, first_hour=5)


def test_a_late_search_says_which_drives_leave_the_next_day(page):
    Search(page, drives=lambda asked: [drive(DAY, "23:55", "00:45", 1), drive(NEXT, "00:10", "01:00", 2), drive(NEXT, "06:30", "07:20", 3)])
    open_ride_page(page)
    set_trip(page, VEVEY, ZURICH, when=f"{DAY}T23:50")
    tonight, after_midnight, in_the_morning = _cards(page, "ride-matches")
    assert tonight[:2] == ["", "23:55 → 00:45"]                     # leaves on the day searched: no day above its times
    assert after_midnight[1] == "00:10 → 01:00" and _says(after_midnight[0], NEXT)
    assert in_the_morning[1] == "06:30 → 07:20" and _says(in_the_morning[0], NEXT)
    # Above the times, on a line of its own, on the closed card.
    card = page.locator("#ride-matches .match-card").nth(1)
    above, times = card.locator(".trip-start-day").bounding_box(), card.locator(".trip-times").bounding_box()
    assert above["y"] + above["height"] <= times["y"] + 1
    assert card.locator(".match-details").is_hidden()


def test_public_transport_says_when_its_connections_are_the_next_mornings(page):
    Search(page, transit=_morning_connections)
    open_ride_page(page)
    set_trip(page, VEVEY, ZURICH, when=f"{DAY}T23:50")
    page.wait_for_selector("#ride-transit details")
    summary = page.locator("#ride-transit .pt-summary").inner_text()
    # "3 connections · Sat, 5 Dec 05:33 → 06:46 · 1 h 13 min"
    said = re.search(r"· (.+) 05:33 → 06:46 ·", summary)
    assert said and _says(said.group(1), NEXT), summary
    page.click("#ride-transit summary")
    rows = page.locator("#ride-transit .pt-conn")
    assert rows.count() == 3
    for i, clock in enumerate(["05:33 → 06:46", "06:33 → 07:46", "07:33 → 08:46"]):
        assert rows.nth(i).locator(".pt-clock").inner_text() == clock
        assert _says(rows.nth(i).locator(".pt-day").inner_text(), NEXT)


def test_a_ride_with_public_transport_the_next_day_says_so_and_a_search_for_that_day_doesnt(page):
    Search(page, combined=lambda asked: [ride_then_transit(NEXT)])
    open_ride_page(page)
    set_trip(page, VEVEY, ZURICH, when=f"{DAY}T23:50")
    [[above, times, after]] = _cards(page, "ride-combined")
    assert times == "15:55 → 18:58" and _says(above, NEXT) and after == ""
    # The same trip found by a search for its own day: its times alone.
    set_trip(page, VEVEY, ZURICH, when=f"{NEXT}T15:50")
    page.wait_for_function("(when) => lastResults && lastResults.asked.time === when", arg=f"{NEXT}T15:50")
    assert _cards(page, "ride-combined") == [["", "15:55 → 18:58", ""]]


def test_to_arrive_by_a_time_after_midnight_a_trip_the_evening_before_says_so(page):
    # To be there by 01:00: a drive from 22:00 to 23:30 is on the day before the one searched.
    Search(page, drives=lambda asked: [drive(DAY, "22:00", "23:30", 1), drive(NEXT, "00:05", "00:55", 2)])
    open_ride_page(page)
    set_trip(page, VEVEY, ZURICH, when=f"{NEXT}T01:00", kind="arrive")
    cards = {times: above for above, times, _ in _cards(page, "ride-matches")}
    assert _says(cards["22:00 → 23:30"], DAY) and cards["00:05 → 00:55"] == ""


def test_a_trip_that_starts_the_next_day_and_ends_the_day_after_says_both(page):
    late = drive(NEXT, "23:40", "00:30")
    late["dropoff"]["time"] = f"{AFTER}T00:30"
    Search(page, drives=lambda asked: [late])
    open_ride_page(page)
    set_trip(page, VEVEY, ZURICH, when=f"{DAY}T23:50")
    [[above, times, after]] = _cards(page, "ride-matches")
    assert times == "23:40 → 00:30" and _says(above, NEXT) and _says(after.strip("()"), AFTER)


@pytest.mark.parametrize("timezone", ["America/Los_Angeles"])
def test_the_day_is_switzerlands_and_in_the_pages_language_and_fits_a_phone(page, timezone):
    page.set_viewport_size({"width": 337, "height": 700})
    Search(page, drives=lambda asked: [drive(NEXT, "00:10", "01:00")], combined=lambda asked: [ride_then_transit(NEXT)],
           transit=_morning_connections)
    open_ride_page(page, lang="fr")
    set_trip(page, VEVEY, ZURICH, when=f"{DAY}T23:50")
    page.wait_for_selector("#ride-combined .match-card")
    page.wait_for_selector("#ride-transit details")
    page.click("#ride-transit summary")
    days = page.locator(".trip-start-day").all_inner_texts() + page.locator(".pt-day").all_inner_texts()
    assert len(days) == 5 and all(_says(d, NEXT, FRENCH_DAY) for d in days), days
    assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth")
