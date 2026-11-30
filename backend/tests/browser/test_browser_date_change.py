"""
Changing the form takes the results of the search before off the page at
once (docs/passenger-page.md, "Searching"), so that nothing on it acts on
another day than the form says. Issue #91: a "Tickets on SBB" link used
right after a date change opened SBB for the day before. The change starts
no search: the next one is asked for with the Search button.
"""
from browser_helpers import MUSTAIR, SCUOL, Search, day, open_ride_page, press_search, set_trip, ticket_days, transit_option

FIRST, SECOND, THIRD, FOURTH = day(10), day(11), day(12), day(13)


def _search(page):
    return Search(page, transit=lambda asked: transit_option(asked["requested_time"][:10]))


def _open_transit(page):
    page.wait_for_selector("#ride-transit details")
    page.click("#ride-transit summary")


def _change_date(page, to):
    # As a visitor picking a day in the field: its value, then "change".
    page.fill("#ride-date", to)


def test_an_old_ticket_link_cannot_be_used_once_the_date_has_changed(page, context):
    search = _search(page)
    open_ride_page(page)
    set_trip(page, SCUOL, MUSTAIR, when=f"{FIRST}T10:00")
    _open_transit(page)
    assert ticket_days(page) == [FIRST] * 3

    link = page.locator("#ride-results a.pt-book").first
    where = link.bounding_box()
    link.focus()
    opened = []
    context.on("page", lambda tab: opened.append(tab.url))

    # The day changes while the link has the focus (Enter in the date field
    # itself would be asking for the search).
    page.evaluate(
        """(to) => {
          const field = document.getElementById("ride-date");
          field.value = to;
          field.dispatchEvent(new Event("change", { bubbles: true }));
        }""",
        SECOND,
    )
    # At once: nothing of the search before is left.
    assert page.input_value("#ride-date") == SECOND
    assert ticket_days(page) == []
    assert page.locator("#ride-results").is_hidden()
    # By keyboard, where the link had the focus, and by pointer, where it was.
    page.keyboard.press("Enter")
    page.mouse.click(where["x"] + where["width"] / 2, where["y"] + where["height"] / 2)
    page.wait_for_timeout(700)
    assert opened == []
    assert search.days_asked() == [FIRST]  # and no search was started

    press_search(page)
    _open_transit(page)
    assert ticket_days(page) == [SECOND] * 3
    assert search.days_asked() == [FIRST, SECOND]
    with context.expect_page() as tab:
        page.locator("#ride-results a.pt-book").first.click()
    assert f"day={SECOND}" in tab.value.url


def test_a_late_answer_of_the_search_before_is_not_shown(page):
    search = _search(page)
    open_ride_page(page)
    set_trip(page, SCUOL, MUSTAIR, when=f"{FIRST}T10:00")
    _open_transit(page)

    # A search for another day is on its way...
    search.hold()
    _change_date(page, SECOND)
    press_search(page)
    search.wait_until_held(page)
    late = search.take_held()
    # ...when the day changes again, and its answers arrive right after.
    _change_date(page, THIRD)
    search.release(late)
    page.wait_for_timeout(300)
    assert ticket_days(page) == []
    assert page.locator("#ride-transit details").count() == 0
    assert page.locator("#ride-results").is_hidden()

    press_search(page)
    search.wait_until_held(page)
    search.release()
    _open_transit(page)
    assert ticket_days(page) == [THIRD] * 3


def test_a_page_left_after_a_change_comes_back_as_it_was_left(page):
    search = _search(page)
    open_ride_page(page)
    set_trip(page, SCUOL, MUSTAIR, when=f"{FIRST}T10:00")
    _open_transit(page)

    # The day changes and the visitor goes to another page, then comes back.
    _change_date(page, FOURTH)
    page.evaluate("goTo('signin')")
    page.evaluate("goTo('ride')")
    page.wait_for_timeout(500)
    assert search.days_asked() == [FIRST]
    assert page.input_value("#ride-date") == FOURTH and page.locator("#ride-results").is_hidden()

    press_search(page)
    _open_transit(page)
    assert ticket_days(page) == [FOURTH] * 3
    assert search.days_asked() == [FIRST, FOURTH]
