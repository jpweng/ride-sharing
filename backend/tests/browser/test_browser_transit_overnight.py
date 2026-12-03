"""
A connection that arrives on another Swiss day than it left says which day
(Binn -> Soglio: "16:23 -> 07:37" is Saturday's morning); one that arrives
the same day shows the clock alone.
"""
from browser_helpers import MUSTAIR, SCUOL, Search, day, open_ride_page, set_trip, transit_option

DAY = day(10)


def _next_day(iso_day):
    from datetime import date, timedelta
    return (date.fromisoformat(iso_day) + timedelta(days=1)).isoformat()


def _option(asked):
    option = transit_option(asked["requested_time"][:10])
    d, n = DAY, _next_day(DAY)
    rows = [("12:45", d, "21:32", d), ("16:23", d, "07:37", n), ("18:23", d, "08:37", n)]
    for conn, (dep, dd, arr, ad) in zip(option["connections"], rows):
        conn["departure"] = f"{dd}T{dep}:00+0100"
        conn["arrival"] = f"{ad}T{arr}:00+0100"
    return option


def test_overnight_connections_show_the_arrival_day_and_the_same_day_one_does_not(page):
    Search(page, transit=_option)
    open_ride_page(page)
    set_trip(page, SCUOL, MUSTAIR, when=f"{DAY}T10:00")
    page.wait_for_selector("#ride-transit details")
    page.locator("#ride-transit summary").click()
    rows = [r.strip() for r in page.locator("#ride-transit .pt-clock").all_inner_texts()]
    assert len(rows) == 3
    assert rows[0] == "12:45 → 21:32"
    for row, clock in zip(rows[1:], ["07:37", "08:37"]):
        assert clock in row and "(" in row, row
    assert rows[1].startswith("16:23 → 07:37 (")
