"""
What the browser tests of the passenger page have in common: opening the
page, the answers of a search (given by the test, so a test decides what was
found and when it arrives), and a few answers shaped like the API's.
"""
import json
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
VENDOR = Path(__file__).resolve().parent / "vendor"
# What the page loads from another site, and the copy it gets in a test (conftest.py).
LIBRARIES = {
    "https://unpkg.com/leaflet@1.9.4/dist/leaflet.js": (VENDOR / "leaflet-1.9.4" / "leaflet.js", "text/javascript"),
    "https://unpkg.com/leaflet@1.9.4/dist/leaflet.css": (VENDOR / "leaflet-1.9.4" / "leaflet.css", "text/css"),
}

# Places a test searches between, as the page's own search gives them.
SCUOL = {"name": "Scuol-Tarasp", "lat": 46.7947, "lon": 10.2837, "kind": "poi"}
MUSTAIR = {"name": "Müstair, posta", "lat": 46.6270, "lon": 10.4450, "kind": "poi"}


def day(ahead: int) -> str:
    """A date some days from today, "2026-12-10": a search is never for a
    day that has passed (the page takes it back to now)."""
    return (date.today() + timedelta(days=ahead)).isoformat()


def open_ride_page(page, lang="en"):
    """The search page, once it has started: the visitor is known (nobody
    here) and the page is shown."""
    page.goto(f"/?lang={lang}#/ride", wait_until="networkidle")
    page.wait_for_function("document.getElementById('page-ride').classList.contains('active') && typeof startSearch === 'function'")


def set_trip(page, origin, destination, when=None, kind="depart", search=True):
    """Both ends of a trip and, with `when` ("2026-12-10T10:00"), its time,
    as choosing them in the form does, without the place search's requests,
    and the search the Search button starts (`search=False`: the form only)."""
    page.evaluate(
        """([origin, destination, when, kind]) => {
          document.getElementById("ride-time-kind").value = kind;
          if (when) {
            setDateTime("ride", new Date(when));
            rideTimeChosen = true;
          }
          [["ride-origin", origin], ["ride-destination", destination]].forEach(([role, p]) => {
            document.getElementById(`name-${role}`).value = p.name;
            setPointCoords(role, p.lat, p.lon, p.name, p.kind);
          });
        }""",
        [origin, destination, when, kind],
    )
    if search:
        press_search(page)


def press_search(page):
    """The Search button, as a visitor presses it."""
    page.click("#ride-search")


def ticket_days(page) -> list[str]:
    """The day each "Tickets on SBB" link of the results opens SBB for."""
    return page.evaluate(
        """() => [...document.querySelectorAll("#ride-results a.pt-book")].map((a) => new URL(a.href).searchParams.get("day"))"""
    )


def transit_option(day: str, first_hour: int = 10) -> dict:
    """Public transport for the whole trip: three connections, an hour apart."""
    def connection(hour):
        return {
            "departure": f"{day}T{hour:02d}:33:00+0100",
            "arrival": f"{day}T{hour + 1:02d}:46:00+0100",
            "duration": "00d01:13:00",
            "transfers": 1,
            "products": ["B"],
            "legs": [{"category": "B", "number": "811", "operator": {"code": "PAG", "name": "PostAuto", "url": "", "logo_url": ""}}],
            "operators": [{"code": "PAG", "name": "PostAuto", "url": "", "logo_url": ""}],
            "booking_url": f"https://www.sbb.ch/en?stops=Scuol-Tarasp_I8509268~M%C3%BCstair_I8581567&day={day}&time={hour:02d}_33&moment=dep",
        }

    return {
        "from_station": "Scuol-Tarasp",
        "to_station": "Müstair, posta",
        "connections": [connection(first_hour + i) for i in range(3)],
        "fare": {"full_chf": 22.4, "half_chf": 11.2, "approximate": True, "source": "t601", "tariff_km": 58.0},
    }


def drive(day: str, pickup: str, dropoff: str, drive_id: int = 1) -> dict:
    """A drive for the whole trip, picked up and dropped at these times ("07:35")."""
    return {
        "id": drive_id, "driver_id": None, "driver_name": None, "is_demo": 0, "bookable": True, "wider": False,
        "origin_name": "Lausanne", "origin_lat": 46.5197, "origin_lon": 6.6323,
        "destination_name": "Genève", "destination_lat": 46.2044, "destination_lon": 6.1432,
        "departure_time": f"{day}T{pickup}", "seats_available": 3, "seats_booked": 0,
        "route_distance_m": 64972.5, "route_duration_s": 3116.7, "route_source": "osrm",
        "route_geometry": [[6.632248, 46.519656], [6.14835, 46.207494]],
        "pickup": {"lat": 46.519656, "lon": 6.632248, "gap_km": 0.4, "time": f"{day}T{pickup}", "name": "Lausanne, St-François", "walk_min": 6},
        "dropoff": {"lat": 46.207494, "lon": 6.14835, "gap_km": 0.5, "time": f"{day}T{dropoff}", "name": "Genève-Mt-Blanc (lac)",
                    "onward": {"walk_min": 13, "car_min": 2, "transit_min": None, "walk_km": 1.1, "car_km": 1.1, "source": "osrm"}},
        "ride_km": 62.8, "time_diff_min": 0, "score": 1.0, "driver_rating": None, "driver_photo": None,
        "price_chf": 12.0, "price_by_passengers": [12.0, 12.0, 11.7], "driver_price_chf": 12.5,
        "train_fare": {"full_chf": 23.8, "half_chf": 11.9, "approximate": True, "source": "t601", "tariff_km": 62.8},
        "first_mile_transit": None, "last_mile_transit": None,
    }


def drive_with_walks(day: str, starts: str, pickup: str, dropoff: str, arrives: str, drive_id: int = 1,
                     pickup_km: float = 1.3, dropoff_km: float = 0.5, named: bool = True) -> dict:
    """A drive for the whole trip as a search gives it since the walks count
    (meeting_points.py): the car's `pickup` and `dropoff`, and the
    passenger's own `starts` and `arrives`, the walks between them counted
    (a time equal to the car's: no walk counted at that end)."""
    def minutes(a, b):
        return (int(b[:2]) * 60 + int(b[3:])) - (int(a[:2]) * 60 + int(a[3:]))

    match = drive(day, pickup, dropoff, drive_id)
    to_pickup, from_dropoff = minutes(starts, pickup), minutes(dropoff, arrives)
    match["pickup"].update(gap_km=pickup_km, walk_min=to_pickup or round(pickup_km * 1.3 * 12) or None)
    match["dropoff"].update(gap_km=dropoff_km)
    match["dropoff"]["onward"].update(walk_min=from_dropoff or round(dropoff_km * 1.3 * 12), walk_km=round(dropoff_km * 1.3, 1))
    if not named:
        match["pickup"]["name"] = match["dropoff"]["name"] = None
    match.update(starts=f"{day}T{starts}", arrives=f"{day}T{arrives}", total_min=minutes(starts, arrives))
    return match


def ride_then_transit(day: str, drive_id: int = 2) -> dict:
    """A ride first, then public transport: the car passes 1.3 km from the
    passenger's start at 16:15, a 20-minute walk they start at 15:55; the
    train leaves the stop at 17:14 and arrives at 18:58."""
    return {
        "id": drive_id, "driver_id": None, "driver_name": None, "is_demo": 0, "bookable": True,
        "origin_name": "Lausanne", "origin_lat": 46.5197, "origin_lon": 6.6323,
        "destination_name": "Fribourg", "destination_lat": 46.8065, "destination_lon": 7.1619,
        "departure_time": f"{day}T16:00", "seats_available": 3, "seats_booked": 0,
        "route_distance_m": 76354.9, "route_duration_s": 3391.7, "route_source": "osrm",
        "route_geometry": [[6.632248, 46.519656], [7.152546, 46.820596]],
        "shape": "ride_then_transit",
        "pickup": {"lat": 46.474249, "lon": 6.841646, "gap_km": 1.3, "time": f"{day}T16:15", "name": None, "walk_min": 20},
        "dropoff": {"lat": 46.820596, "lon": 7.152546, "gap_km": 121.6, "time": f"{day}T16:55", "name": "Granges-Paccot, Agy", "walk_min": None},
        "ride_km": 53.2, "time_diff_min": 5,
        "transit": {
            "from_station": "Granges-Paccot, Agy", "to_station": "Zürich HB",
            "connection": {
                "departure": f"{day}T17:14:00+0100", "arrival": f"{day}T18:58:00+0100", "duration": "00d01:44:00",
                "transfers": 1, "products": ["IC"],
                "legs": [{"category": "IC", "number": "8", "operator": {"code": "SBB", "name": "SBB CFF FFS", "url": "", "logo_url": ""}}],
                "operators": [{"code": "SBB", "name": "SBB CFF FFS", "url": "", "logo_url": ""}],
                "booking_url": f"https://www.sbb.ch/en?stops=Granges-Paccot,+Agy_I8589177~Z%C3%BCrich+HB_I8503000&day={day}&time=17_14&moment=dep",
            },
            "fare": {"full_chf": 51.0, "half_chf": 25.5, "approximate": True, "source": "t601", "tariff_km": 152.4},
        },
        "change": {"name": "Granges-Paccot, Agy", "lat": 46.820813, "lon": 7.153617},
        "starts": f"{day}T15:55", "arrives": f"{day}T18:58", "total_min": 183, "vs_transit_min": 38,
        "transit_alone_fare": {"full_chf": 64.0, "half_chf": 32.0, "approximate": True, "source": "t601", "tariff_km": 205.2},
        "driver_rating": None, "driver_photo": None, "driver_price_chf": 14.5,
        "price_chf": 10.1, "price_by_passengers": [10.1, 10.1, 9.9],
        "train_fare": {"full_chf": 21.2, "half_chf": 10.6, "approximate": True, "source": "t601", "tariff_km": 53.2},
    }


class Search:
    """The three requests of a search (the drives, public transport alone,
    the rides with public transport), answered by the test in place of the
    server. Each answer is made from the request, so it is for the day that
    was asked for:

        Search(page, transit=lambda asked: transit_option(asked["requested_time"][:10]))

    hold() keeps the requests that come from then on without an answer, as
    a slow server would; release() answers them, or those given.
    """

    def __init__(self, page, drives=None, combined=None, transit=None):
        self._answers = {
            "match": lambda asked: {
                "driver_matches": drives(asked) if drives else [], "combined_matches": [], "transit_option": None,
                "search_radius_km": 10.0, "wider_radius_km": 30.0,
            },
            "match/combined": lambda asked: {"combined_matches": combined(asked) if combined else []},
            "match/transit": lambda asked: {"transit_option": transit(asked) if transit else None},
        }
        self.asked = []  # (which request, what it asked), in order
        self.held = []
        self._holding = False
        for path in self._answers:
            page.route(f"**/api/{path}", self._on_request)

    def _on_request(self, route):
        self.asked.append((route.request.url.split("/api/")[1], json.loads(route.request.post_data)))
        if self._holding:
            self.held.append(route)
        else:
            self._answer(route)

    def _answer(self, route):
        path = route.request.url.split("/api/")[1]
        body = self._answers[path](json.loads(route.request.post_data))
        route.fulfill(status=200, content_type="application/json", body=json.dumps(body))

    def hold(self):
        self._holding = True

    def wait_until_held(self, page, timeout_ms=5000):
        """Until a search is waiting for its answer (the page starts it a
        moment after the form changes)."""
        waited = 0
        while not self.held and waited < timeout_ms:
            page.wait_for_timeout(50)
            waited += 50
        assert self.held, "no search is waiting for its answer"

    def take_held(self) -> list:
        """The requests kept so far, out of the keeping: release(them) answers them later."""
        held, self.held = self.held, []
        return held

    def release(self, routes=None):
        if routes is None:
            self._holding = False
            routes = self.take_held()
        for route in routes:
            self._answer(route)

    def days_asked(self) -> list[str]:
        """The day of each search's first request, in order."""
        return [asked["requested_time"][:10] for path, asked in self.asked if path == "match"]
