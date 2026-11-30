"""
The results of a search go the moment the passenger form changes, and the
next search is the passenger's to ask for, with the Search button or Enter
(docs/passenger-page.md, "Searching"): a ticket link left on the page would
open SBB for the day that was in the form before, and a search for every
change would ask the roads and the timetable several times for one trip.
Static checks of the files, as for the rest of the page; the behaviour
itself runs in the browser (tests/browser/test_browser_search_button.py,
test_browser_date_change.py).
"""
import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
APP = (FRONTEND / "app.js").read_text()
PASSENGER = (FRONTEND / "passenger.js").read_text()


def _function(source, name):
    """A top-level function's text, up to its closing brace at the margin."""
    return re.search(rf"^(?:async )?function {name}\(.*?^}}", source, re.M | re.S).group(0)


def test_every_change_of_the_form_takes_the_results_away_and_starts_no_search():
    changed = _function(PASSENGER, "formChanged")
    assert "resultsGone();" in changed and "findRide" not in changed and "startSearch" not in changed
    # The date, the hour and the minutes; leave at or arrive by; a place
    # (the swap button sets both).
    times = PASSENGER[PASSENGER.index('["ride-date", "ride-hour", "ride-minute"].forEach'):]
    assert "formChanged();" in times[:times.index("});\n});") + 8]
    kind = PASSENGER[PASSENGER.index('document.getElementById("ride-time-kind").addEventListener("change"'):]
    assert "formChanged();" in kind[:kind.index("});") + 3]
    assert re.search(r'addEventListener\("point:set", \(e\) => \{\s*if \(RIDE_ROLES\.includes\(e\.detail\.role\)\) formChanged\(\);', PASSENGER)
    # No timer starts a search any more.
    assert "setTimeout" not in PASSENGER


def test_a_search_starts_where_the_passenger_asks_for_one():
    # One place calls the search: startSearch.
    assert len(re.findall(r"\bfindRide\(\)", PASSENGER + APP)) == 2  # its definition, and startSearch's call
    assert "findRide();" in _function(PASSENGER, "startSearch")
    # The button and Enter in the form; a key held down is one search, and
    # Enter that chose a place in a field's list (default prevented) is none.
    assert 'document.getElementById("ride-search").addEventListener("click", startSearch);' in PASSENGER
    assert 'if (e.key !== "Enter" || e.defaultPrevented || e.repeat || e.target.closest("button")) return;' in PASSENGER
    # Besides them, what continues a search already asked for: the trip the
    # page remembers, signing in while results show, a request's "See the drives".
    calls = re.findall(r"^.*\bstartSearch\b(?!\(\) \{).*$", PASSENGER, re.M)
    assert [line.strip() for line in calls if not line.strip().startswith("//")] == [
        'document.getElementById("ride-search").addEventListener("click", startSearch);',
        'if (startSearch() && e.target.matches("input[type=text]")) e.target.blur();',
        'window.addEventListener("ride:search", startSearch);',
        "else if (tripSearched) startSearch();",
        "startSearch();",
        "if (rideSearchOwed) startSearch();",
    ]
    assert "startSearch();" in _function(PASSENGER, "restoreTrip")
    assert 'window.dispatchEvent(new CustomEvent("ride:search"));' in _function(APP, "repeatSearch")
    assert APP.count("ride:search") == 1 and "startSearch()" not in APP.replace("passenger.js: startSearch", "")


def test_nothing_of_the_search_before_stays():
    gone = _function(PASSENGER, "resultsGone")
    # The drives, the rides with public transport and public transport alone:
    # every place a ticket link or a seat's button is.
    assert '["ride-matches", "ride-combined", "ride-transit"].forEach((id) => (document.getElementById(id).innerHTML = ""));' in gone
    assert 'document.getElementById("ride-results").hidden = true;' in gone
    # Nor is it drawn again (another language, a booking that changes).
    assert "lastResults = null;" in gone
    assert "if (lastResults && " in APP and "if (lastResults) renderResults();" in (FRONTEND / "bookings.js").read_text()
    # The same when a search starts, while it runs.
    searching = _function(APP, "resultsSearching")
    for part in ("ride-combined", "ride-transit"):
        assert f'document.getElementById("{part}").innerHTML = "";' in searching
    assert "lastResults = null;" in searching
    # A ticket link is only ever in those parts.
    html = (FRONTEND / "index.html").read_text()
    assert "pt-book" not in html
    assert APP.count("ticketsLink(") == 2  # its definition, and a connection's line
    for script in FRONTEND.glob("*.js"):
        if script.name not in ("app.js", "combined.js"):
            assert "ticketsLink(" not in script.read_text(), script.name


def test_an_answer_on_its_way_is_not_shown_after_the_change():
    # The change takes a new number: the answers of the search before find
    # another number than theirs. So does the next search.
    assert "searchNumber++;" in _function(PASSENGER, "resultsGone")
    assert "return ++searchNumber;" in _function(APP, "resultsSearching")
    find = _function(APP, "findRide")
    assert "const search = resultsSearching();" in find and "++searchNumber" not in find
    assert find.count("if (search !== searchNumber) return;") == 3


def test_a_search_asked_for_on_another_page_starts_when_the_search_page_shows():
    start = _function(PASSENGER, "startSearch")
    assert start.index("rideSearchOwed = true;") < start.index("findRide();")
    assert "if (rideSearchOwed) startSearch();" in PASSENGER[PASSENGER.index("PAGES.ride.onShow = "):]
    # The page as when first opened owes no search, nor does a form that changed since.
    assert "rideSearchOwed = false;" in _function(PASSENGER, "clearTrip")
    assert "rideSearchOwed = false;" in _function(PASSENGER, "formChanged")
