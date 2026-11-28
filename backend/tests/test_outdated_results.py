"""
The results of a search go the moment the passenger form changes, before the
new search starts (docs/passenger-page.md, "Searching"): a ticket link left
on the page would open SBB for the day that was in the form before. Static
checks of the files, as for the rest of the page; the behaviour itself runs
in the browser.
"""
import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
APP = (FRONTEND / "app.js").read_text()
PASSENGER = (FRONTEND / "passenger.js").read_text()


def _function(source, name):
    """A top-level function's text, up to its closing brace at the margin."""
    return re.search(rf"^(?:async )?function {name}\(.*?^}}", source, re.M | re.S).group(0)


def test_the_results_go_before_the_search_is_delayed():
    soon = _function(PASSENGER, "searchSoon")
    # At once, then the delay: not inside the function the timer runs.
    assert soon.index("resultsSearching();") < soon.index("setTimeout(")
    assert "resultsSearching" not in soon[soon.index("setTimeout("):]
    # Only when a search follows: both ends set, on the page shown.
    assert soon.index("if (!canSearch()) return;") < soon.index("resultsSearching();")


def test_every_change_of_the_form_goes_through_it():
    # The date, the hour and the minutes; leave at or arrive by; a place
    # (the swap button sets both).
    times = PASSENGER[PASSENGER.index('["ride-date", "ride-hour", "ride-minute"].forEach'):]
    assert "searchSoon(400);" in times[:times.index("});\n});") + 8]
    assert 'document.getElementById("ride-time-kind").addEventListener("change", () => searchSoon());' in PASSENGER
    assert re.search(r'addEventListener\("point:set", \(e\) => \{\s*if \(RIDE_ROLES\.includes\(e\.detail\.role\)\) searchSoon\(\);', PASSENGER)
    # Nothing else starts a search.
    assert len(re.findall(r"\bfindRide\(\)", PASSENGER + APP)) == 2  # its definition, and searchSoon's call


def test_nothing_of_the_search_before_stays():
    searching = _function(APP, "resultsSearching")
    # The drives, the rides with public transport and public transport alone:
    # every place a ticket link or a seat's button is.
    assert 'document.getElementById("ride-matches").innerHTML = `<div class="empty-state">${esc(t("ride.searching"))}</div>`;' in searching
    for part in ("ride-combined", "ride-transit"):
        assert f'document.getElementById("{part}").innerHTML = "";' in searching
    # Nor is it drawn again (another language, a booking that changes).
    assert "lastResults = null;" in searching
    assert "if (lastResults && " in APP and "if (lastResults) renderResults();" in (FRONTEND / "bookings.js").read_text()
    # A ticket link is only ever in those parts.
    html = (FRONTEND / "index.html").read_text()
    assert "pt-book" not in html
    assert APP.count("ticketsLink(") == 2  # its definition, and a connection's line
    for script in FRONTEND.glob("*.js"):
        if script.name not in ("app.js", "combined.js"):
            assert "ticketsLink(" not in script.read_text(), script.name


def test_an_answer_on_its_way_is_not_shown_after_the_change():
    # The change takes the next search's number: the answers of the one
    # before find another number than theirs.
    assert "return ++searchNumber;" in _function(APP, "resultsSearching")
    find = _function(APP, "findRide")
    assert "const search = resultsSearching();" in find and "++searchNumber" not in find
    assert find.count("if (search !== searchNumber) return;") == 3


def test_a_page_left_before_its_search_started_searches_when_it_shows_again():
    soon = _function(PASSENGER, "searchSoon")
    timer = soon[soon.index("setTimeout("):]
    assert soon.index("rideSearchOwed = true;") < soon.index("setTimeout(")
    assert timer.index("if (!canSearch()) return;") < timer.index("rideSearchOwed = false;") < timer.index("findRide();")
    assert "if (rideSearchOwed) searchSoon();" in PASSENGER[PASSENGER.index("PAGES.ride.onShow = "):]
    # The page as when first opened owes no search.
    assert "rideSearchOwed = false;" in _function(PASSENGER, "clearTrip")
