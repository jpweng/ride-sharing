"""
Every time on the site is Swiss local time, whatever the visitor's device
says (issue #112). A ride with public transport mixes times without an offset
(the car, the walks) and times with one (the train): on a device in another
time zone the train used to show hours away from the car and from SBB's link.
"""
import pytest
from browser_helpers import Search, day, open_ride_page, ride_then_transit, set_trip

DAY = day(10)
VEVEY = {"name": "Vevey", "lat": 46.46296, "lon": 6.84345, "kind": "poi"}
ZURICH = {"name": "Zürich HB", "lat": 47.3779, "lon": 8.5403, "kind": "poi"}


@pytest.mark.parametrize("timezone", ["Europe/Zurich", "America/Los_Angeles", "Asia/Tokyo"])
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
