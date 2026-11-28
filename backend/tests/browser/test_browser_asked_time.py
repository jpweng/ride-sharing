"""
A card says when its trip doesn't keep the time asked for
(docs/search-limits.md, frontend/asked_time.js), and a ride with public
transport counts the walk to the car in its times (docs/combined-trips.md,
issue #70): what a passenger reads on the cards of a search.
"""
from browser_helpers import Search, day, drive, open_ride_page, ride_then_transit, set_trip

DAY = day(10)
LAUSANNE = {"name": "Lausanne", "lat": 46.5167, "lon": 6.6291, "kind": "place"}
GENEVE = {"name": "Genève", "lat": 46.2102, "lon": 6.1424, "kind": "place"}
VEVEY = {"name": "Vevey", "lat": 46.46296, "lon": 6.84345, "kind": "poi"}
ZURICH = {"name": "Zürich HB", "lat": 47.3779, "lon": 8.5403, "kind": "poi"}


def _cards(page, section):
    """Each card of a section: its times, and its note about the time asked for ("" without one)."""
    page.wait_for_selector(f"#{section} .match-card")
    return page.evaluate(
        """(section) => [...document.querySelectorAll(`#${section} .match-card`)].map((card) => [
          card.querySelector(".trip-times").textContent,
          (card.querySelector(".asked-time-note") || { textContent: "" }).textContent,
        ])""",
        section,
    )


def test_a_drive_that_leaves_before_the_time_asked_for_says_so(page):
    Search(page, drives=lambda asked: [drive(DAY, "07:35", "08:25", 1), drive(DAY, "08:40", "09:30", 2)])
    open_ride_page(page)
    set_trip(page, LAUSANNE, GENEVE, when=f"{DAY}T08:00")
    assert _cards(page, "ride-matches") == [
        ["07:35 → 08:25", "Leaves 25 min before the time you asked for (08:00)"],
        ["08:40 → 09:30", ""],  # later than asked: what "Leave at" means
    ]
    # On the card itself, right under its times, the card closed.
    note = page.locator("#ride-matches .match-card").first.locator(".trip-line + .asked-time-note")
    assert note.is_visible()
    assert page.locator("#ride-matches .match-card").first.locator(".match-details").is_hidden()


def test_the_note_is_in_the_pages_language(page):
    Search(page, drives=lambda asked: [drive(DAY, "07:35", "08:25")])
    open_ride_page(page, lang="fr")
    set_trip(page, LAUSANNE, GENEVE, when=f"{DAY}T08:00")
    assert _cards(page, "ride-matches") == [["07:35 → 08:25", "Départ 25 min avant l'heure demandée (08:00)"]]


def test_a_ride_with_public_transport_counts_the_walk_to_the_car(page):
    Search(page, combined=lambda asked: [ride_then_transit(DAY)])
    open_ride_page(page)
    set_trip(page, VEVEY, ZURICH, when=f"{DAY}T16:10")
    # The car passes at 16:15, a 20-minute walk away: the trip starts at 15:55.
    assert _cards(page, "ride-combined") == [["15:55 → 18:58", "Leaves 15 min before the time you asked for (16:10)"]]
    card = page.locator("#ride-combined .match-card")
    assert card.locator(".trip-duration").inner_text() == "3 h 03"
    assert "20 min on foot to the pickup (1.3 km)" in card.inner_text()

    card.click()
    steps = card.locator(".combined-step")
    times = [steps.nth(i).locator(".combined-time").inner_text() for i in range(steps.count())]
    assert times == ["15:55 → 16:15", "16:15 → 16:55", "17:14 → 18:58"]  # on foot, by car, by train
    assert "On foot to the pickup" in steps.nth(0).inner_text()
    assert "Granges-Paccot, Agy" in steps.nth(1).inner_text()


def test_to_arrive_by_a_time_a_trip_that_ends_after_it_says_so(page):
    Search(page, combined=lambda asked: [ride_then_transit(DAY)], drives=lambda asked: [drive(DAY, "17:00", "17:50")])
    open_ride_page(page)
    set_trip(page, VEVEY, ZURICH, when=f"{DAY}T18:30", kind="arrive")
    assert _cards(page, "ride-combined") == [["15:55 → 18:58", "Arrives 28 min after the time you asked for (18:30)"]]
    assert _cards(page, "ride-matches") == [["17:00 → 17:50", ""]]  # there before the time: nothing to say
