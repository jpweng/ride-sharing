"""
A drive for the whole trip counts the walk to and from the car
(docs/passenger-page.md, backend/meeting_points.py): its card starts when
the passenger leaves and ends when they are there, as a ride with public
transport does since issue #70, and its details give the walks as steps.
"""
from browser_helpers import Search, day, drive_with_walks, open_ride_page, set_trip

DAY = day(10)
LAUSANNE = {"name": "Lausanne", "lat": 46.5167, "lon": 6.6291, "kind": "place"}
GENEVE = {"name": "Genève", "lat": 46.2102, "lon": 6.1424, "kind": "place"}


def _card(page, drives, when, kind="depart"):
    Search(page, drives=lambda asked: drives)
    open_ride_page(page)
    set_trip(page, LAUSANNE, GENEVE, when=f"{DAY}T{when}", kind=kind)
    card = page.locator("#ride-matches .match-card").first
    card.wait_for()
    return card


def _steps(card):
    steps = card.locator(".combined-step")
    return [(steps.nth(i).locator(".combined-time").inner_text(), steps.nth(i).locator(".combined-what").inner_text().split("\n")[0])
            for i in range(steps.count())]


def test_the_card_is_the_passengers_trip_not_the_cars(page):
    # The car passes at 16:15, 1.3 km from the start: 20 minutes on foot,
    # and 8 more from the drop-off to the destination.
    card = _card(page, [drive_with_walks(DAY, "15:55", "16:15", "17:05", "17:13")], when="16:10")
    assert card.locator(".trip-times").inner_text() == "15:55 → 17:13"
    assert card.locator(".trip-duration").inner_text() == "1 h 18"
    # Leaving at 15:55 is before the 16:10 asked for, though the car's 16:15 isn't.
    assert card.locator(".asked-time-note").inner_text() == "Leaves 15 min before the time you asked for (16:10)"
    # Beyond a short walk the card says it, in place of the distance alone.
    closed = card.inner_text()
    assert "20 min on foot to the pickup (1.3 km)" in closed and "pickup 1.3 km from your start" not in closed
    assert "on foot from the drop-off" not in closed  # 500 m: a short walk, in the details only

    card.click()
    assert _steps(card) == [
        ("15:55 → 16:15", "On foot to the pickup"),
        ("16:15 → 17:05", "By car from Lausanne, St-François to Genève-Mt-Blanc (lac)"),
        ("17:05 → 17:13", "On foot to your destination"),
    ]
    walk = card.locator(".combined-step").first
    assert "about 20 min · pickup 1.3 km from your start" in walk.inner_text()
    assert "travelmode=walking" in walk.locator("a.directions-link").get_attribute("href")
    details = card.locator(".match-details").inner_text()
    # The walks are steps: not said again as lines of their own. The other ways on from the drop-off still are.
    assert "To the pickup:" not in details
    assert "From the drop-off: 2 min by car" in details and "From the drop-off: 13 min on foot" not in details
    # How far it is from the time asked for, as the passenger makes the trip.
    assert "15 min earlier" in details and "5 min later" not in details


def test_a_car_at_the_door_is_one_step(page):
    card = _card(page, [drive_with_walks(DAY, "16:15", "16:15", "17:05", "17:05", pickup_km=0.1, dropoff_km=0.1)], when="16:10")
    assert card.locator(".trip-times").inner_text() == "16:15 → 17:05"
    assert card.locator(".asked-time-note").count() == 0
    card.click()
    assert [times for times, _ in _steps(card)] == ["16:15 → 17:05"]


def test_too_far_to_walk_the_trip_is_counted_from_the_car_and_says_how_far(page):
    # 9 km from the start: no walk. The card says the distance, and the details how to get there.
    card = _card(page, [drive_with_walks(DAY, "16:15", "16:15", "17:05", "17:13", pickup_km=9.0)], when="16:10")
    assert card.locator(".trip-times").inner_text() == "16:15 → 17:13"
    assert "pickup 9 km from your start" in card.inner_text() and "on foot to the pickup" not in card.inner_text()
    card.click()
    assert [text for _, text in _steps(card)] == ["By car from Lausanne, St-François to Genève-Mt-Blanc (lac)", "On foot to your destination"]
    assert "pickup 9 km from your start" in card.locator(".combined-step").first.inner_text()


def test_without_the_stops_names_the_car_is_still_a_step_between_the_walks(page):
    card = _card(page, [drive_with_walks(DAY, "15:55", "16:15", "17:05", "17:13", named=False)], when="16:10")
    card.click()
    assert _steps(card) == [("15:55 → 16:15", "On foot to the pickup"), ("16:15 → 17:05", "By car"), ("17:05 → 17:13", "On foot to your destination")]


def test_to_arrive_by_a_time_the_walk_from_the_drop_off_counts(page):
    # Dropped off at 08:58, 13 minutes on foot from the destination: there at 09:11.
    card = _card(page, [drive_with_walks(DAY, "08:08", "08:08", "08:58", "09:11", pickup_km=0.1, dropoff_km=0.8)], when="09:00", kind="arrive")
    assert card.locator(".trip-times").inner_text() == "08:08 → 09:11"
    assert card.locator(".asked-time-note").inner_text() == "Arrives 11 min after the time you asked for (09:00)"
    card.click()
    assert "11 min later" in card.locator(".match-details").inner_text()
