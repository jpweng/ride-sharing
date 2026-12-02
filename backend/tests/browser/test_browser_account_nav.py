"""
The account controls in the top navigation (mode switch, name, demo badge,
sign out) fit a phone's screen in every language: the page never scrolls
sideways (issue #116). Italian's labels are the longest: where they don't
fit next to the mode switch, the account goes to a row of its own.
"""
import pytest

from browser_helpers import open_ride_page

DEMO_USER = {
    "id": 1,
    "name": "Jean Dupont",
    "is_demo": True,
    "profile_complete": True,
}


def _answer(body):
    return lambda route: route.fulfill(json=body)


def _overflow(page):
    return page.evaluate(
        """() => {
          const r = document.querySelector('nav.tabs [data-action="sign-out"]').getBoundingClientRect();
          return {
            doc: document.documentElement.scrollWidth,
            view: document.documentElement.clientWidth,
            left: r.left,
            right: r.right,
          };
        }"""
    )


def _as_the_demo_user(page, width):
    """The search page at a phone's width, signed in as the demo's Jean Dupont."""
    page.set_viewport_size({"width": width, "height": 700})
    page.route("**/api/auth/me", lambda route: route.fulfill(json={"user": DEMO_USER}))
    # The server knows no such session: its other answers would sign the page out (401).
    empty = {
        "bookings": {"as_passenger": [], "as_driver": []},
        "requests": [],
        "notifications": {"notifications": [], "unread": 0},
        "ride_requests": [],
    }
    for path, answer in empty.items():
        page.route(f"**/api/{path}", _answer(answer))
    open_ride_page(page)
    page.wait_for_selector('nav.tabs [data-action="sign-out"]')


def _language(page, lang):
    # The header's own width isn't this test's: on a font wider than a phone's its last button is partly cut.
    page.click(f'.lang-picker [data-lang="{lang}"]', force=True)
    page.wait_for_function("(lang) => document.documentElement.lang === lang", arg=lang)
    if lang == "it":
        page.wait_for_function(
            "document.querySelector('nav.tabs [data-action=\"sign-out\"]').textContent === 'Disconnettersi'"
        )


# 337 px is the report's; 360 px is most Android phones, 390 px most iPhones, 320 px the smallest still in use.
@pytest.mark.parametrize("width", [320, 337, 360, 390])
@pytest.mark.parametrize("mode", ["passenger", "driver"])
def test_the_sign_out_button_fits_a_phone_in_every_language(page, mode, width):
    _as_the_demo_user(page, width)
    page.evaluate("(mode) => setMode(mode)", mode)

    # EN, then IT, then EN and IT again, as in the report.
    for lang in ("en", "it", "en", "it", "de", "fr", "it"):
        _language(page, lang)
        box = _overflow(page)
        assert box["doc"] <= box["view"], (lang, mode, box)
        assert 0 <= box["left"] and box["right"] <= box["view"], (lang, mode, box)


def _rows(page):
    """Where the account is: next to the mode switch ("beside") or on a row of its own ("under")."""
    return page.evaluate(
        """() => {
          const top = (selector) => document.querySelector(selector).getBoundingClientRect();
          const [mode, account] = [top("nav.tabs .mode-switch"), top("nav.tabs #account")];
          return account.top >= mode.bottom ? "under" : "beside";
        }"""
    )


def test_the_account_takes_a_second_row_only_when_it_doesnt_fit(page):
    # Italian's labels don't fit next to each other on the report's screen: the account goes under the switch...
    _as_the_demo_user(page, 337)
    _language(page, "it")
    assert _rows(page) == "under"
    # ...with its name in full there, which a single row cuts short.
    name = page.locator("nav.tabs #account a")
    assert name.evaluate("(a) => a.scrollWidth <= a.clientWidth")
    # English fits on one row on a wide phone, and stays on one: the name isn't what decides.
    page.set_viewport_size({"width": 430, "height": 700})
    _language(page, "en")
    assert _rows(page) == "beside"
