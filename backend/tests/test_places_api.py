"""
The index of named places asked over the API (routes/places.py,
docs/place-search.md): the places a visitor is typing the name of, and what
is at a point of the map, in the shape of Photon's answers.
"""
import pytest
from fastapi.testclient import TestClient

import places
from main import app
from test_places import LINES, index, place  # noqa: F401 (fixture)


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def _names(response):
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["type"] == "FeatureCollection"
    return [f["properties"]["name"] for f in body["features"]]


def test_a_search_gives_the_places_typed(client, index):
    assert _names(client.get("/api/places", params={"q": "bahnhof bern"}))[0] == "Bern"
    assert _names(client.get("/api/places", params={"q": "kunsth zur"})) == ["Kunsthaus"]
    assert _names(client.get("/api/places", params={"q": "nothing of that name"})) == []
    assert _names(client.get("/api/places", params={"q": ""})) == []


def test_a_search_is_shaped_like_photons(client, index):
    feature = client.get("/api/places", params={"q": "hotel bern", "lang": "fr"}).json()["features"][0]
    assert feature["type"] == "Feature" and feature["geometry"] == {"type": "Point", "coordinates": [7.446, 46.949]}
    assert feature["properties"] == {
        "name": "Hotel Bern", "city": "Bern", "street": "Zeughausgasse", "postcode": "3011",
        "countrycode": "CH", "country": "Suisse", "osm_key": "tourism", "osm_value": "hotel",
    }


def test_a_search_takes_the_maps_point_and_a_limit(client, index):
    # Two shops of a chain: the one near the point first.
    near_st_gallen = client.get("/api/places", params={"q": "migros", "lat": 47.42, "lon": 9.37}).json()["features"]
    assert [f["properties"]["city"] for f in near_st_gallen] == ["St. Gallen", "Lausanne"]
    assert len(_names(client.get("/api/places", params={"q": "bern", "limit": 2}))) == 2


def test_what_is_at_a_point(client, index):
    # A stop is not found by a search, but is there on the map.
    assert _names(client.get("/api/places/at", params={"lat": 46.9480, "lon": 7.4478, "radius": 30})) == ["Zytglogge"]
    assert _names(client.get("/api/places/at", params={"lat": 46.0, "lon": 7.0})) == []


@pytest.mark.parametrize("path, params", [
    ("/api/places", {}),  # nothing typed
    ("/api/places", {"q": "x" * 201}),
    ("/api/places", {"q": "bern", "lat": 91, "lon": 7}),
    ("/api/places", {"q": "bern", "limit": 0}),
    ("/api/places", {"q": "bern", "limit": 21}),
    ("/api/places", {"q": "bern", "lang": "english"}),
    ("/api/places/at", {"lat": 46.9}),
    ("/api/places/at", {"lat": 46.9, "lon": 181}),
    ("/api/places/at", {"lat": 46.9, "lon": 7.4, "radius": 0}),
    ("/api/places/at", {"lat": 46.9, "lon": 7.4, "radius": 5000}),
])
def test_what_cannot_be_asked(client, index, path, params):
    assert client.get(path, params=params).status_code == 422


def test_anybody_may_ask(client, index):
    # No session: the address fields are there before anybody signs in.
    assert client.cookies.get("session") is None
    assert client.get("/api/places", params={"q": "bern"}).status_code == 200


def test_without_an_index_it_says_it_is_unavailable(client, tmp_path, monkeypatch):
    monkeypatch.setenv(places.DB_ENV, str(tmp_path / "missing.db"))
    for path, params in (("/api/places", {"q": "bern"}), ("/api/places/at", {"lat": 46.9, "lon": 7.4})):
        response = client.get(path, params=params)
        assert response.status_code == 503 and response.json()["detail"]["code"] == "places_unavailable"


def test_a_file_that_is_no_index_is_unavailable_too(client, tmp_path, monkeypatch):
    (tmp_path / "places.db").write_bytes(b"not a database, whatever its name" * 100)
    monkeypatch.setenv(places.DB_ENV, str(tmp_path / "places.db"))
    response = client.get("/api/places", params={"q": "bern"})
    assert response.status_code == 503 and response.json()["detail"]["code"] == "places_unavailable"


def test_a_newer_index_is_read_without_a_restart(client, index, tmp_path):
    assert _names(client.get("/api/places", params={"q": "seehotel"})) == []
    # As places_fetch.py does: built next to it, then put in its place.
    newer = tmp_path / "places.db.part"
    places.build([*LINES, place("Seehotel", "tourism", "hotel", 9.69, 47.50, city="Bregenz", country="at")], str(newer))
    newer.replace(tmp_path / "places.db")
    assert _names(client.get("/api/places", params={"q": "seehotel"})) == ["Seehotel"]
