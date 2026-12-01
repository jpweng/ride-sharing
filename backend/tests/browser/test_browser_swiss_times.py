"""
Every time on the site is Swiss local time, whatever the visitor's device
says (issue #112). A ride with public transport mixes times without an offset
(the car, the walks) and times with one (the train): on a device in another
time zone the train used to show hours away from the car and from SBB's link.
And "now" was the device's: from Los Angeles, a search for now asked for a
time nine hours ago in Switzerland.
"""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from browser_helpers import Search, day, open_ride_page, ride_then_transit, set_trip

ZONES = ["Europe/Zurich", "America/Los_Angeles", "Asia/Tokyo"]

DAY = day(10)
VEVEY = {"name": "Vevey", "lat": 46.46296, "lon": 6.84345, "kind": "poi"}
ZURICH = {"name": "Zürich HB", "lat": 47.3779, "lon": 8.5403, "kind": "poi"}


@pytest.mark.parametrize("timezone", ZONES)
def test_a_ride_with_public_transport_reads_the_same_in_any_time_zone(page, timezone):
    Search(page, combined=lambda asked: [ride_then_transit(DAY)])
    open_ride_page(page)
    set_trip(page, VEVEY, ZURICH, when=f"{DAY}T16:10")
    card = page.locator("#ride-combined .match-card").first
    card.wait_for()
    assert card.locator(".trip-times").inner_text() == "15:55 → 18:58"
    card.click()
    steps = card.locator(".combined-step .combined-time")
    times = [steps.nth(i).inner_text() for i in range(steps.count())]
    assert times == ["15:55 → 16:15", "16:15 → 16:55", "17:14 → 18:58"]
    # The ticket link opens SBB at the departure the card shows: 19 minutes after the car arrives.
    href = card.locator("a.pt-book").get_attribute("href")
    assert f"day={DAY}" in href and "time=17_14" in href
    car_arrives = times[1].split(" → ")[1]
    train_leaves = times[2].split(" → ")[0]

    def minutes(clock):
        return int(clock[:2]) * 60 + int(clock[3:])

    assert minutes(train_leaves) - minutes(car_arrives) == 19


# --- "Now" is now in Switzerland ---------------------------------------------------
def _swiss_now():
    return datetime.now(ZoneInfo("Europe/Zurich")).replace(tzinfo=None, second=0, microsecond=0)


def _is_about(time, expected):
    """A time of the form is "now" rounded up to five minutes, a moment later."""
    return expected - timedelta(minutes=1) <= datetime.fromisoformat(time) <= expected + timedelta(minutes=7)


def _asked_for(page, search):
    page.wait_for_function("lastResults !== null")
    return search.asked[0][1]["requested_time"]


@pytest.mark.parametrize("timezone", ZONES)
def test_the_form_proposes_the_swiss_time(page, timezone):
    before = _swiss_now()
    open_ride_page(page)
    assert _is_about(page.evaluate("getDateTime('ride')"), before)
    # No day that has passed in Switzerland, which isn't always the device's day.
    assert page.get_attribute("#ride-date", "min") in (before.date().isoformat(), _swiss_now().date().isoformat())
    # A drive is proposed for in two hours, there too.
    assert _is_about(page.evaluate("getDateTime('drive')"), before + timedelta(hours=2))


@pytest.mark.parametrize("timezone", ZONES)
def test_a_search_for_now_asks_for_now_in_switzerland(page, timezone):
    search = Search(page)
    open_ride_page(page)
    before = _swiss_now()
    set_trip(page, VEVEY, ZURICH)
    assert _is_about(_asked_for(page, search), before)


def _on_the_five_minutes(time):
    return time - timedelta(minutes=time.minute % 5)


@pytest.mark.parametrize("timezone", ["Asia/Tokyo"])
def test_a_time_still_ahead_in_switzerland_is_kept_on_a_device_where_it_has_passed(page, timezone):
    # Tokyo is eight hours ahead: in two hours in Switzerland was six hours ago on the device's clock.
    search = Search(page)
    open_ride_page(page)
    chosen = _on_the_five_minutes(_swiss_now() + timedelta(hours=2)).isoformat(timespec="minutes")
    set_trip(page, VEVEY, ZURICH, when=chosen)
    assert _asked_for(page, search) == chosen


@pytest.mark.parametrize("timezone", ["America/Los_Angeles"])
def test_a_time_that_has_passed_in_switzerland_goes_back_to_now_on_a_device_where_it_is_ahead(page, timezone):
    # Los Angeles is nine hours behind: two hours ago in Switzerland is seven hours ahead on the device's clock.
    search = Search(page)
    open_ride_page(page)
    before = _swiss_now()
    passed = _on_the_five_minutes(before - timedelta(hours=2)).isoformat(timespec="minutes")
    set_trip(page, VEVEY, ZURICH, when=passed)
    asked = _asked_for(page, search)
    assert asked != passed and _is_about(asked, before)
