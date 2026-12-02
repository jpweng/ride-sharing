"""
The account controls in the top navigation (mode switch, name, demo badge,
sign out) fit a narrow phone screen in every language: the page never scrolls
sideways. Italian's labels are the longest.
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


@pytest.mark.parametrize("mode", ["passenger", "driver"])
def test_the_sign_out_button_fits_at_337px_in_every_language(page, mode):
    page.set_viewport_size({"width": 337, "height": 700})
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
    page.evaluate("(mode) => setMode(mode)", mode)

    # EN, then IT, then EN and IT again, as in the report.
    for lang in ("en", "it", "en", "it", "de", "fr", "it"):
        page.click(f'.lang-picker [data-lang="{lang}"]')
        page.wait_for_function("(lang) => document.documentElement.lang === lang", arg=lang)
        if lang == "it":
            page.wait_for_function(
                "document.querySelector('nav.tabs [data-action=\"sign-out\"]').textContent === 'Disconnettersi'"
            )
        box = _overflow(page)
        assert box["doc"] <= box["view"], (lang, mode, box)
        assert 0 <= box["left"] and box["right"] <= box["view"], (lang, mode, box)
