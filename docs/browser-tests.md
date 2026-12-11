# Browser tests

Most of the test suite calls the server's code directly. The tests in
[backend/tests/browser/](../backend/tests/browser/) run the site in a real browser instead, a
headless Chromium driven by [Playwright](https://playwright.dev/python/): they open the page,
type, click, press keys, and check what the page then shows. They are for what only happens in a
browser: what shows and when, the keyboard, a link that must not be there while a search is
running.

The other tests of the pages (`test_passenger_page.py`, `test_asked_time.py`...) read the files:
they notice a line that went missing, not a page that does the wrong thing. A fix for something a
page did wrong comes with a browser test that fails without it.

## Running them

```bash
uv run playwright install chromium   # once, and again after Playwright's version changes
uv run pytest                        # everything
uv run pytest backend/tests/browser  # these only
uv run pytest -m "not browser"       # everything else
```

Without the browser they are **skipped** on a developer's machine, and they **fail** in CI (the
`CI` variable), where a skipped test would pass unnoticed. Both workflows that run the suite
([ci.yml](../.github/workflows/ci.yml) on a pull request, [deploy.yml](../.github/workflows/deploy.yml)
before a deployment) install the browser first: the headless build of the version the pinned
`playwright` package asks for, with its system libraries. A new version of the package (Dependabot)
brings its own browser.

## What a test runs against

[conftest.py](../backend/tests/browser/conftest.py) gives a test:

- **`server`**: the site itself (`uvicorn main:app`) on a free port, once for the whole run, on an
  empty database of its own, without demo drives. The road and timetable services are given an
  address nothing answers at: like the rest of the suite, these tests depend on no service
  outside.
- **`context`** and **`page`**: a visitor who has never been here, on a phone's screen (390 px),
  in Switzerland's time zone (a test puts the device elsewhere with
  `@pytest.mark.parametrize("timezone", ["America/Los_Angeles"])`), without the service worker (it would answer requests in the test's
  place). A test fails on any error the page's scripts throw, whatever else it checks.
- **No other site is reached.** A request to one is refused and listed in `context.refused`. Two
  exceptions, answered here: the map library the page loads from unpkg.com comes from a copy in
  [vendor/](../backend/tests/browser/vendor/) (a test checks it is the version `index.html` asks
  for), and a ticket link opens an empty page in place of sbb.ch, so a test can read which
  address it opened.

## The answers of a search

A test of the passenger page usually decides what a search finds, and when the answer arrives.
`Search` in [browser_helpers.py](../backend/tests/browser/browser_helpers.py) answers the three
requests of a search (`/api/match`, `/api/match/transit`, `/api/match/combined`) in the server's
place, from functions of what was asked:

```python
search = Search(page, transit=lambda asked: transit_option(asked["requested_time"][:10]))
open_ride_page(page)
set_trip(page, SCUOL, MUSTAIR, when=f"{day(10)}T10:00")   # the form, and the Search button

search.hold()                 # from now on a search waits, as with a slow server
page.fill("#ride-date", day(11))
assert ticket_days(page) == []
press_search(page)
search.release()              # its answers arrive
```

The same file has answers shaped like the API's (`drive`, `ride_then_transit`, `transit_option`)
and `day(n)`, a date `n` days from today: a search is never for a day that has passed.
`test_browser_site.py` answers nothing in the server's place: a search there goes to the server
and back.

## Writing one

- A new file `backend/tests/browser/test_browser_<topic>.py`; the folder gives it the `browser`
  marker.
- Act as a visitor does (`page.fill`, `page.click`, `page.keyboard.press`) for what the test is
  about; `set_trip()` and the page's own functions (`page.evaluate`) are for getting there.
- Wait for what the page shows (`page.wait_for_selector`, `search.wait_until_held(page)`), not
  for a length of time, except to let a moment pass in which nothing must happen.
- Check that the test fails without the change it is for.
- A place search is answered by the test too (`test_browser_place_fields.py`): the fields ask
  geo.admin.ch, which a test never reaches, and the site's own index of named places
  (`/api/places`, [Place search](place-search.md)), which the tests' server doesn't have. `Source` in
  `test_browser_place_search.py` answers one of them late, never or with an error; it does the
  same for the lookups of a click on the map (`test_browser_map_pick.py`).

## What is covered

| File | What a visitor does | Issue |
| --- | --- | --- |
| `test_browser_site.py` | opens the pages; a search goes to the server and back | |
| `test_browser_date_change.py` | changes the date while results show: nothing of the search before can be used, a late answer isn't shown, and no search starts | #91 |
| `test_browser_search_button.py` | fills the form in: no search until the Search button or Enter; one search for a trip with its date, hour and minutes; a missing end is said | |
| `test_browser_asked_time.py` | reads the cards: a trip that leaves before the time asked for says so, and counts the walk to the car | #70 |
| `test_browser_place_fields.py` | chooses From and To by keyboard: the highlighted place is named to a screen reader, Enter chooses it | #69 |
| `test_browser_drive_walk.py` | reads a drive's card: it starts when they leave for the pickup and ends when they are there, with the walks as steps | |
| `test_browser_price_loading.py` | reads a card whose ticket price the server is still asking for: "Loading the price…", then the price in place, the card still open; what shows when the price never comes | |
| `test_browser_account_nav.py` | switches language on a phone, signed in: the sign-out button stays on the screen, on a second row where the labels are long | #116 |
| `test_browser_transit_overnight.py` | reads trips that end after midnight: the connection, the card and the step that crosses it name the day | #118 |
| `test_browser_start_day.py` | searches late in the evening: a trip that leaves the next day says which day, on cards and on public transport's rows | |
| `test_browser_ticket_price.py` | reads what a ticket costs: the estimate, or "price on SBB's site" on a line the tariff says nothing about | #94 |
| `test_browser_transit_loading.py` | waits for public transport under "Nobody is driving this way": the page says it is checking public transport | |
| `test_browser_place_search.py` | types a place while one of the two place services is slow, down or never answers: the list shows what the other one found, and adds the late places at their rank; the lines that answer the typed words best come first | |
| `test_browser_own_places.py` | types a named place and clicks on the map, with nothing standing in for the site's own index of places: the site finds the place and names the point, and no other service is told the words or the point; without an index, towns and addresses still show | |
| `test_browser_swiss_times.py` | uses the site from a device in Los Angeles or Tokyo: every time shown is Swiss time, and "now" is now in Switzerland | #112 |
