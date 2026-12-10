"""
Tests for the index of named places (places.py): what goes into it from a
data file, what a search finds and in which order, and what is at a point
of the map. The data here is a handful of lines shaped like the ones of
Photon's data files.
"""
import json
import sqlite3

import pytest

import places


def place(name, key, value, lon, lat, importance=0.0001, city="Bern", country="ch", names=None, housenumber=None, **address):
    """A line of a data file: one place."""
    content = {
        "place_id": f"{name}-{key}-{lon}", "osm_key": key, "osm_value": value, "importance": importance,
        "address": {"city": city, "state": "Bern/Berne", "county": "Verwaltungskreis Bern-Mittelland", **address},
        "country_code": country, "centroid": [lon, lat],
    }
    if name or names:
        content["name"] = {**({"name": name} if name else {}), **(names or {})}
    if housenumber:
        content["housenumber"] = housenumber
    if "postcode" in address:
        content["postcode"] = content["address"].pop("postcode")
    # As the data files write them: every line but the first after a space.
    return ' {"type":"Place","content":[' + json.dumps(content, ensure_ascii=False, separators=(",", ":")) + "]}\n"


HEADER = json.dumps({"type": "NominatimDumpFile", "content": {"version": "0.1.0", "generator": "photon", "data_timestamp": "2026-12-06T00:02:28.000+00:00"}}) + "\n"
COUNTRIES = json.dumps({"type": "CountryInfo", "content": [
    {"country_code": "ch", "name": {"name": "Schweiz/Suisse/Svizzera/Svizra", "name:fr": "Suisse"}},
    {"country_code": "de", "name": {"name": "Deutschland", "name:fr": "Allemagne", "name:ja": "ドイツ"}},
]}) + "\n"

LINES = [
    HEADER,
    COUNTRIES,
    # Stations: a point of the map, and the stops of its tracks under the same name.
    place("Bern", "railway", "station", 7.4391, 46.9488, importance=0.43),
    place("Bern", "railway", "stop", 7.4395, 46.9490),
    place("Bern Bahnhof Parking", "amenity", "parking", 7.4380, 46.9480),
    place("Zürich Hauptbahnhof", "railway", "station", 8.5403, 47.3782, importance=0.46, city="Zürich",
          names={"alt_name": "Zürich HB", "name:fr": "Zurich Gare Centrale"}),
    # A main station the data gives no importance, and a better known one of the same town.
    place("Lausanne", "railway", "station", 6.6291, 46.5168, city="Lausanne"),
    place("Lausanne-Flon", "railway", "halt", 6.6305, 46.5207, importance=0.38, city="Lausanne"),
    place("Gare de triage", "railway", "yard", 6.5300, 46.5300, city="Denges"),
    # Hotels of Bern: one with the town in its name, a better known one without.
    place("Hotel Bern", "tourism", "hotel", 7.4460, 46.9490, importance=0.17, street="Zeughausgasse", postcode="3011"),
    place("Schweizerhof", "tourism", "hotel", 7.4400, 46.9480, importance=0.32, street="Bahnhofplatz", housenumber="11", postcode="3011"),
    place("Hotel Bernerhof", "tourism", "hotel", 8.0340, 46.6240, city="Grindelwald"),
    # Museums of the same name.
    place("Kunsthaus", "tourism", "museum", 8.5481, 47.3703, importance=0.45, city="Zürich", street="Heimplatz"),
    place("Kunsthaus", "tourism", "museum", 9.0680, 47.0400, importance=0.29, city="Glarus"),
    # Two shops of a chain, as important as each other.
    place("Migros", "shop", "supermarket", 6.6330, 46.5200, city="Lausanne"),
    place("Migros", "shop", "supermarket", 9.3760, 47.4240, city="St. Gallen"),
    # Found by its street, its village, its postcode.
    place("Kiosk im Camping", "shop", "kiosk", 9.5570, 47.4880, city="Thal", street="Rheinspitzweg", postcode="9423",
          other=["Altenrhein", "CH-SG", "Wahlkreis Rorschach"]),
    # Across the border, inside the box; and outside it.
    place("Konzil", "amenity", "restaurant", 9.1760, 47.6600, city="Konstanz", country="de"),
    place("Kunsthaus", "tourism", "museum", 13.3700, 52.5100, importance=0.9, city="Berlin", country="de"),
    # Not places to meet at: a street, a town, a hiking signpost.
    place("Kunsthausweg", "highway", "residential", 8.0440, 47.3890, city="Aarau"),
    place("Bern", "place", "city", 7.4474, 46.9480, importance=0.7),
    place("Lausanne", "place", "city", 6.6328, 46.5218, importance=0.69, city=None),
    place("Kunsthaus", "information", "guidepost", 8.5480, 47.3700, city="Zürich"),
    # A stop: on the map only.
    place("Zytglogge", "highway", "bus_stop", 7.4478, 46.9480),
    # Addresses.
    place(None, "building", "yes", 7.4474, 46.9481, housenumber="2", street="Kornhausplatz", postcode="3011"),
    place(None, "building", "yes", 7.4476, 46.9483, housenumber="6", street="Kornhausplatz", postcode="3011"),
    place(None, "building", "yes", 7.4600, 46.9600, housenumber="40", street="Viktoriastrasse", postcode="3013"),
    place(None, "building", "yes", 7.4479, 46.9479),  # nothing to call it by
]


@pytest.fixture
def index(tmp_path, monkeypatch):
    """An index made from LINES, and the one the module reads."""
    path = tmp_path / "places.db"
    built = places.build(LINES, str(path))
    monkeypatch.setenv(places.DB_ENV, str(path))
    places.forget()
    yield built
    places.forget()


def found(text, **more):
    """What a search finds, as "name, town"."""
    return [f"{f['properties']['name']}, {f['properties'].get('city')}" for f in places.search(text, **more)["features"]]


# ---------------------------------------------------------------------
# What goes into the index
# ---------------------------------------------------------------------
def test_build_keeps_places_to_meet_at_and_addresses(index):
    assert index == {"places": 16, "searchable": 14, "addresses": 3, "data_timestamp": "2026-12-06T00:02:28.000+00:00"}
    assert places.available()
    known = places.info()
    assert known["schema"] == str(places.SCHEMA_VERSION) and json.loads(known["bbox"]) == list(places.BBOX)


def test_places_are_numbered_from_the_most_important_down(index, tmp_path):
    rows = sqlite3.connect(tmp_path / "places.db").execute("SELECT name, city, importance FROM place ORDER BY id").fetchall()
    assert [row[2] for row in rows] == sorted((row[2] for row in rows), reverse=True)
    # A station counts for more than what the data says of it.
    assert rows[0][:2] == ("Zürich Hauptbahnhof", "Zürich") and rows[0][2] == pytest.approx(0.46 + places.TYPE_BONUS[("railway", "station")])
    assert rows[1][:2] == ("Bern", "Bern")


def test_a_main_station_the_data_knows_nothing_of_is_known_as_its_town_is(index, tmp_path):
    # Lausanne's station has no importance in the data, Lausanne-Flon has: the
    # station named as its town gets a share of the town's, read after it.
    rows = dict(sqlite3.connect(tmp_path / "places.db").execute("SELECT name, importance FROM place WHERE osm_value IN ('station', 'halt')"))
    assert rows["Lausanne"] == pytest.approx(0.0001 + places.TYPE_BONUS[("railway", "station")] + places.MAIN_STATION_SHARE * 0.69)
    assert found("lausanne")[:2] == ["Lausanne, Lausanne", "Lausanne-Flon, Lausanne"]
    assert found("gare de lau") == ["Lausanne, Lausanne", "Lausanne-Flon, Lausanne"]
    # One with an importance keeps it, and so does a station of another name.
    assert rows["Bern"] == pytest.approx(0.43 + places.TYPE_BONUS[("railway", "station")])
    assert rows["Lausanne-Flon"] == pytest.approx(0.38 + places.TYPE_BONUS[("railway", "halt")])


def test_build_replaces_an_index(tmp_path):
    path = str(tmp_path / "places.db")
    places.build(LINES, path)
    assert places.build([HEADER, place("Kunsthaus", "tourism", "museum", 8.5481, 47.3703)], path)["places"] == 1


def test_a_file_of_another_country_gives_what_is_inside_the_box(tmp_path):
    lines = [HEADER, COUNTRIES, *(place(f"Gasthaus {n}", "amenity", "restaurant", 9.17 + n, 47.66, country="de") for n in range(4))]
    assert places.build(lines, str(tmp_path / "places.db"))["places"] == 2  # 9.17 and 10.17; the box ends at 10.6


def test_a_line_written_another_way_is_read_all_the_same(tmp_path):
    # The data files write "centroid":[x,y], which tells a line outside the
    # box without reading it. Spaces, or one object a line without the list.
    inside, outside = place("Konzil", "amenity", "restaurant", 9.1760, 47.6600), place("Konzil", "amenity", "restaurant", 13.37, 52.51)
    spaced = [line.strip().replace('"centroid":[', '"centroid": [ ').replace('{"type":"Place"', '{ "type": "Place"') + "\n" for line in (inside, outside)]
    alone = [line.replace('"content":[{', '"content":{').replace("}]}", "}}") for line in (inside, outside)]
    assert places.build([HEADER, *spaced], str(tmp_path / "spaced.db"))["places"] == 1
    assert places.build([HEADER, *alone], str(tmp_path / "alone.db"))["places"] == 1
    assert places._may_be_inside(inside, places.BBOX) and not places._may_be_inside(outside, places.BBOX)
    assert places._may_be_inside(spaced[1], places.BBOX)  # not told: read, then left out


def test_several_files_one_after_the_other(tmp_path):
    later = HEADER.replace("2026-12-06", "2026-12-07")
    built = places.build([*LINES, later, COUNTRIES, place("Seehotel", "tourism", "hotel", 9.69, 47.50, country="at")], str(tmp_path / "places.db"))
    assert built["places"] == 17 and built["data_timestamp"].startswith("2026-12-07")


# ---------------------------------------------------------------------
# Searching
# ---------------------------------------------------------------------
def test_a_place_is_found_by_the_first_letters_of_its_words(index):
    assert found("kun") == ["Kunsthaus, Zürich", "Kunsthaus, Glarus"]  # the better known first
    assert found("kunsth zur") == ["Kunsthaus, Zürich"]
    assert found("unsthaus") == []  # not by letters inside a word


def test_accents_and_capitals_do_not_matter(index):
    assert found("ZURICH hauptbahnhof") == found("zürich hauptbahnhof") == ["Zürich Hauptbahnhof, Zürich"]


def test_a_place_is_found_by_its_other_names(index):
    assert found("zürich hb") == ["Zürich Hauptbahnhof, Zürich"]
    assert found("gare centrale") == ["Zürich Hauptbahnhof, Zürich"]


def test_a_place_is_found_by_its_kind_in_the_sites_languages(index):
    # The station named "Bern", before the car park that has both words in
    # its name; last, a hotel of Bern on Bahnhofplatz.
    assert found("bahnhof bern") == ["Bern, Bern", "Bern Bahnhof Parking, Bern", "Schweizerhof, Bern"]
    assert found("stazione losanna") == [] and found("gare lausanne") == ["Lausanne, Lausanne", "Lausanne-Flon, Lausanne"]
    assert found("albergo") == ["Schweizerhof, Bern", "Hotel Bern, Bern", "Hotel Bernerhof, Grindelwald"]


def test_small_words_are_left_out_unless_being_typed(index):
    assert found("gare de lausanne") == found("gare d'lausanne") == ["Lausanne, Lausanne", "Lausanne-Flon, Lausanne"]
    assert places.typed_words("Restaurant zur Post") == ["restaurant", "post"]
    assert places.typed_words("kunsthaus zur") == ["kunsthaus", "zur"]  # on the way to "zürich"
    assert places.typed_words("a") == [] and places.typed_words(" ' \" * ") == []


def test_words_in_the_name_come_before_words_in_the_town(index):
    # "Hotel Bern" first, though the Schweizerhof is better known; the
    # Bernerhof is not in Bern, but has the letters in its name.
    assert found("hotel bern") == ["Hotel Bern, Bern", "Hotel Bernerhof, Grindelwald", "Schweizerhof, Bern"]
    assert found("hotel bern", limit=2) == ["Hotel Bern, Bern", "Hotel Bernerhof, Grindelwald"]


def test_a_place_is_found_by_its_street_village_and_postcode_last(index):
    assert found("kiosk rheinspitzweg") == found("kiosk altenrhein") == found("kiosk 9423") == ["Kiosk im Camping, Thal"]
    assert found("schweizerhof bahnhofplatz") == ["Schweizerhof, Bern"]
    # Not by its canton or district: "bern" is not every place of the canton.
    assert found("kiosk rorschach") == [] and "Hotel Bernerhof, Grindelwald" not in found("hotel mittelland")


def test_the_objects_of_one_place_are_one_line(index):
    # The station and the stop of its tracks, both "Bern" in Bern. After
    # the places named so, the other one of the town.
    assert found("bern") == ["Bern, Bern", "Hotel Bern, Bern", "Bern Bahnhof Parking, Bern", "Hotel Bernerhof, Grindelwald", "Schweizerhof, Bern"]


def test_what_is_no_place_to_meet_at_is_not_found(index):
    assert found("kunsthausweg") == []  # a street
    assert found("zytglogge") == []  # a stop: on the map only
    assert found("triage") == []  # a yard of the railway
    assert all(f["properties"]["osm_key"] != "information" for f in places.search("kunsthaus")["features"])
    assert all(f["properties"]["countrycode"] != "DE" for f in places.search("kunsthaus")["features"])  # Berlin: outside the box


def test_the_nearer_of_two_equals_comes_first(index):
    assert found("migros", lat=47.42, lon=9.37) == ["Migros, St. Gallen", "Migros, Lausanne"]
    assert found("migros", lat=46.52, lon=6.63) == ["Migros, Lausanne", "Migros, St. Gallen"]
    # Being near doesn't put a place before one that is far better known.
    assert found("kunsthaus", lat=47.04, lon=9.07) == ["Kunsthaus, Zürich", "Kunsthaus, Glarus"]


def test_a_word_that_matches_more_than_a_search_reads_still_finds_the_ones_nearby(tmp_path, monkeypatch):
    many = [place(f"Kiosk {n}", "shop", "kiosk", 6.2 + n * 0.001, 46.2, city="Genève") for n in range(places.CANDIDATES + 50)]
    path = tmp_path / "many.db"
    places.build([HEADER, *many, place("Kiosk am See", "shop", "kiosk", 9.3760, 47.4240, city="St. Gallen")], str(path))
    monkeypatch.setenv(places.DB_ENV, str(path))
    places.forget()
    assert found("kiosk", lat=47.42, lon=9.37)[0] == "Kiosk am See, St. Gallen"
    assert "Kiosk am See, St. Gallen" not in found("kiosk")  # the last of them all, without a point
    assert len(found("kiosk")) == 12
    places.forget()


def test_the_answer_is_shaped_like_photons(index):
    answer = places.search("schweizerhof", lang="fr")
    assert answer["type"] == "FeatureCollection"
    assert answer["features"] == [{
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [7.44, 46.948]},
        "properties": {"name": "Schweizerhof", "city": "Bern", "street": "Bahnhofplatz", "housenumber": "11", "postcode": "3011",
                       "countrycode": "CH", "country": "Suisse", "osm_key": "tourism", "osm_value": "hotel"},
    }]
    # A country's name in the language asked for, or its own.
    assert places.search("konzil", lang="fr")["features"][0]["properties"]["country"] == "Allemagne"
    assert places.search("konzil", lang="it")["features"][0]["properties"]["country"] == "Deutschland"


def test_typed_words_cannot_break_the_question(index):
    for text in ['"', 'kunst"haus', "kunsthaus*", "NEAR(a b)", "name : x", "a AND b OR c NOT d", "(", "kunsthaus -zürich", "{name} : kunsthaus", "x" * 500]:
        places.search(text)
    assert found('"kunsthaus" (zürich)') == ["Kunsthaus, Zürich"]
    assert places.search("")["features"] == [] and places.search("k")["features"] == []


# ---------------------------------------------------------------------
# What is at a point
# ---------------------------------------------------------------------
def at(lat, lon, radius_m):
    """What is around a point, nearest first: names, or "street number"."""
    return [f["properties"].get("name") or f"{f['properties']['street']} {f['properties']['housenumber']}"
            for f in places.at(lat, lon, radius_m)["features"]]


def test_the_places_and_addresses_around_a_point_nearest_first(index):
    # On Kornhausplatz in Bern: its houses, and the stop.
    assert at(46.9480, 7.4474, 40) == ["Kornhausplatz 2", "Zytglogge", "Kornhausplatz 6"]
    assert at(46.9480, 7.4474, 15) == ["Kornhausplatz 2"]
    assert at(46.9480, 7.4474, 300) == ["Kornhausplatz 2", "Zytglogge", "Kornhausplatz 6", "Hotel Bern"]
    assert at(46.80, 8.20, 300) == []


def test_a_point_gives_stops_and_addresses_with_what_the_page_shows(index):
    by_label = {f["properties"].get("name") or f["properties"]["housenumber"]: f for f in places.at(46.9480, 7.4474, 40)["features"]}
    assert by_label["Zytglogge"]["properties"] == {"name": "Zytglogge", "city": "Bern", "countrycode": "CH", "country": "Schweiz/Suisse/Svizzera/Svizra",
                                                   "osm_key": "highway", "osm_value": "bus_stop"}
    assert by_label["2"]["properties"] == {"city": "Bern", "street": "Kornhausplatz", "housenumber": "2", "postcode": "3011",
                                           "countrycode": "CH", "country": "Schweiz/Suisse/Svizzera/Svizra", "osm_key": "building", "osm_value": "yes"}
    assert by_label["2"]["geometry"]["coordinates"] == [pytest.approx(7.4474), pytest.approx(46.9481)]


def test_a_point_reads_the_cells_around_it(index):
    # Viktoriastrasse 40 is in another cell of the map than the point asked.
    assert places._cell(46.9600, 7.4600) != places._cell(46.9598, 7.4597)
    assert at(46.9598, 7.4597, 60) == ["Viktoriastrasse 40"]
    # A radius is never more than a kilometre, whatever is asked.
    assert "Bern" not in at(46.9600, 7.4600, 50_000) and "Viktoriastrasse 40" in at(46.9600, 7.4600, 50_000)


def test_a_point_gives_few_of_many(tmp_path, monkeypatch):
    crowd = [place(f"Stand {n}", "shop", "kiosk", 7.4474 + n * 0.00001, 46.9480) for n in range(30)]
    houses = [place(None, "building", "yes", 7.4474, 46.9480 + n * 0.00001, housenumber=str(n + 1), street="Marktgasse") for n in range(30)]
    path = tmp_path / "crowd.db"
    places.build([HEADER, *crowd, *houses], str(path))
    monkeypatch.setenv(places.DB_ENV, str(path))
    places.forget()
    got = at(46.9480, 7.4474, 100)
    assert len(got) == places.AT_PLACES + places.AT_ADDRESSES
    assert [g for g in got if g.startswith("Stand")] == [f"Stand {n}" for n in range(places.AT_PLACES)]
    assert [g for g in got if g.startswith("Marktgasse")] == [f"Marktgasse {n + 1}" for n in range(places.AT_ADDRESSES)]
    places.forget()


# ---------------------------------------------------------------------
# Without an index
# ---------------------------------------------------------------------
def test_without_an_index_it_says_so_once(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv(places.DB_ENV, str(tmp_path / "missing.db"))
    monkeypatch.setattr(places, "_missing_said", False)
    with caplog.at_level("WARNING", logger="uvicorn.error"):
        assert not places.available() and not places.available()
    assert [r.getMessage() for r in caplog.records if "No place index" in r.getMessage()] == [
        f"No place index at {tmp_path / 'missing.db'}: no named places (docs/place-search.md)"
    ]


def test_the_command_line_builds_and_asks(tmp_path, capsys):
    data, path = tmp_path / "places.jsonl", str(tmp_path / "places.db")
    data.write_text("".join(LINES), encoding="utf-8")
    assert places.main(["build", path, str(data)]) == 0
    assert json.loads(capsys.readouterr().out)["places"] == 16
    assert places.main(["search", path, "kunsthaus", "zur"]) == 0
    assert capsys.readouterr().out == "Kunsthaus, Heimplatz, Zürich, CH, tourism=museum\n"
    assert places.main(["at", path, "46.9480", "7.4474", "15"]) == 0
    assert capsys.readouterr().out == "Kornhausplatz, 2, 3011, Bern, CH, building=yes\n"
    assert places.main([]) == 2
    places.forget()
