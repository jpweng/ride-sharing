"""
Named places (hotels, shops, stations, venues...) and what is at a point of
the map, from an index of our own (docs/place-search.md).

The index is one SQLite file, built from the data files GraphHopper
publishes for Photon (OpenStreetMap's places, one JSON object a line):

    python backend/places.py build places.db < places.jsonl

and read here by the two questions the pages ask (routes/places.py):

    search("kunsthaus zur")      the places a visitor is typing the name of
    at(47.3703, 8.5481, 100)     the places and addresses around a point

Both answer in the shape of Photon's API ({"features": [...]}), which the
pages asked before: the same code reads either.

It is a small search, not a search engine: a place is found by the words
typed, each from its first letters ("kunsth zur"), without tolerance for
typing mistakes. Three kinds of match, the best first (search()):

  1. every word is in the place's names or its kind ("bahnhof bern" is the
     station named Bern: a station is also found by "bahnhof", "gare"...);
  2. every word is in its names, its kind or its town ("hotel bern");
  3. every word is somewhere: its street, village, quarter, postcode too.

Within a kind of match, the important places come first (OpenStreetMap's
importance, as Photon's data gives it, and a bonus for stations), and the
ones near the point the map is looking at. The places are numbered from
the most important down: a search reads its matches in that order and
stops early, so a word that matches thousands of places costs no more.

The file holds three things:

  place        a named place: where, its name and address, what it is
  place_words  the words a place is found by (SQLite FTS5), by place.id:
               its names and kind, its town, and the rest
  address      a house number of a street, for the nearest address to a
               point; by cell of the map, so that the ones around a point
               are read together
"""
import json
import logging
import math
import os
import re
import sqlite3
import sys
import threading
from typing import Iterable, Iterator

logger = logging.getLogger("uvicorn.error")

DB_ENV = "PLACES_DB"
DEFAULT_DB = "/app/places.db"
SCHEMA_VERSION = 1

# What the index covers: Switzerland and a strip of its neighbours
# (min lon, min lat, max lon, max lat), as the pages' search did before.
BBOX = (5.8, 45.7, 10.6, 47.9)

# Not places to meet at: towns and streets come from geo.admin.ch, the rest
# is forests, rivers, fire hydrants, hiking signposts...
SKIPPED_KEYS = frozenset({
    "place", "highway", "boundary", "landuse", "natural", "waterway", "emergency", "power", "man_made", "information",
    "tunnel", "water", "junction", "lock",
})
# Of the railway, the places people know by name; not its yards, switches
# and platforms.
RAILWAY_VALUES = frozenset({"station", "halt", "tram_stop"})
# A stop is a place to meet, though a "highway" or a point of the track for
# OpenStreetMap: a click on the map proposes it. A search doesn't.
STOPS = frozenset({("highway", "bus_stop"), ("railway", "stop")})

# Added to a place's importance: where people meet, first.
TYPE_BONUS = {
    ("railway", "station"): 0.2,
    ("railway", "halt"): 0.15,
    ("amenity", "bus_station"): 0.1,
    ("aeroway", "aerodrome"): 0.1,
    ("aerialway", "station"): 0.05,
    ("amenity", "ferry_terminal"): 0.05,
}

# The data gives some main stations no importance at all (Lausanne,
# Schaffhausen, Biel/Bienne in December 2026), and "lausanne" then finds
# Lausanne-Flon first. A station that bears its town's name and has none gets
# this share of the town's: what such stations have where the data says both
# (half of them between 0.33 and 0.77 of the town's, 0.55 in the middle).
MAIN_STATION_SHARE = 0.55
NO_IMPORTANCE = 0.01
TOWNS = frozenset({"city", "town", "village", "municipality"})

# Words a kind of place is also found by, in the site's languages
# ("bahnhof aarau", "ospedale lugano"): by OpenStreetMap's value. Single
# words that mean nothing else.
TYPE_WORDS = {
    "station": "bahnhof gare stazione station",
    "halt": "bahnhof gare stazione station",
    "bus_station": "busbahnhof bushof autostazione",
    "hotel": "hotel hôtel albergo",
    "hostel": "hostel jugendherberge ostello",
    "restaurant": "restaurant ristorante",
    "cafe": "café cafe caffè",
    "hospital": "spital krankenhaus hôpital ospedale hospital",
    "clinic": "klinik clinique clinica",
    "pharmacy": "apotheke pharmacie farmacia",
    "school": "schule école scuola",
    "university": "universität université università university uni",
    "supermarket": "supermarkt supermarché supermercato",
    "bank": "bank banque banca",
    "parking": "parkplatz parkhaus parking parcheggio",
    "place_of_worship": "kirche église chiesa",
    "museum": "museum musée museo",
    "cinema": "kino cinéma cinema",
    "theatre": "theater théâtre teatro",
    "library": "bibliothek bibliothèque biblioteca",
    "aerodrome": "flughafen flugplatz aéroport aeroporto airport",
    "stadium": "stadion stade stadio",
    "swimming_pool": "schwimmbad hallenbad piscine piscina",
    "camp_site": "camping campingplatz",
    "townhall": "gemeindehaus rathaus stadthaus mairie municipio",
    "police": "polizei police polizia",
    "fuel": "tankstelle",
}

# The names a place is found by ("Zürich HB" is an alt_name of Zürich
# Hauptbahnhof): not the ones it had before.
NAME_KEYS = ("name", "alt_name", "loc_name", "short_name", "official_name", "int_name", "addr:housename")
LANGUAGES = ("de", "fr", "it", "en", "rm")
# The parts of an address a place is also found by, after its town. Not its
# canton or district: "bern" would find every place between Grindelwald and
# the Jura.
AREA_KEYS = ("other", "suburb", "district", "locality", "neighbourhood", "street")
# "other" has the village inside a municipality (Altenrhein, in Thal), and
# also codes ("CH-NE") and administrative regions, which are left out.
_NOT_A_VILLAGE = re.compile(
    r"^[A-Z]{2}-[A-Z0-9]{1,3}$|verwaltungs|bezirk|wahlkreis|district|distretto|circolo|région|region|arrondissement", re.IGNORECASE
)

# A cell of the map: half a thousandth of a degree, some 550 m north to
# south and 380 m west to east. The addresses of a cell are stored together.
CELL = 0.005
_COLUMNS = 4096  # more than the cells from 0° to BBOX's eastern edge


def _cell(lat: float, lon: float) -> int:
    return int(lat / CELL) * _COLUMNS + int(lon / CELL)


# ---------------------------------------------------------------------
# Building the index
# ---------------------------------------------------------------------
_CENTROID = '"centroid":['  # as the data files write it

_SCHEMA = """
CREATE TABLE place (
    id INTEGER PRIMARY KEY,   -- from the most important place down
    cell INTEGER NOT NULL,
    lat REAL NOT NULL,
    lon REAL NOT NULL,
    name TEXT NOT NULL,
    city TEXT,
    street TEXT,
    housenumber TEXT,
    postcode TEXT,
    country_code TEXT,
    osm_key TEXT NOT NULL,
    osm_value TEXT NOT NULL,
    importance REAL NOT NULL
);
CREATE INDEX place_cell ON place (cell);
CREATE VIRTUAL TABLE place_words USING fts5 (
    name, city, more, content = '', tokenize = "unicode61 remove_diacritics 2", prefix = '2 3 4'
);
CREATE TABLE street (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    postcode TEXT,
    city TEXT,
    country_code TEXT
);
CREATE TABLE address (
    cell INTEGER NOT NULL,
    n INTEGER NOT NULL,
    lat INTEGER NOT NULL,     -- millionths of a degree
    lon INTEGER NOT NULL,
    street INTEGER NOT NULL,
    housenumber TEXT NOT NULL,
    PRIMARY KEY (cell, n)
) WITHOUT ROWID;
CREATE TABLE info (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def _first(value) -> str | None:
    """An address part or a name: the one to show, when the data has several."""
    if isinstance(value, list):
        value = value[0] if value else None
    return value.strip() or None if isinstance(value, str) else None


def _all(value) -> list[str]:
    values = value if isinstance(value, list) else [value]
    return [v for v in values if isinstance(v, str) and v.strip()]


def _in(bbox, lon: float, lat: float) -> bool:
    return bbox[0] <= lon <= bbox[2] and bbox[1] <= lat <= bbox[3]


def _may_be_inside(line: str, bbox) -> bool:
    """Whether a line has a place inside `bbox`, from its coordinates alone,
    without reading the rest of it: most lines of a neighbouring country's
    file are outside, and reading them all would take an hour. A line that
    isn't written as expected is read."""
    start = line.find(_CENTROID)
    if start < 0:
        return '"centroid"' in line
    while start >= 0:
        end = line.find("]", start)
        try:
            lon, lat = line[start + len(_CENTROID):end].split(",")
            if _in(bbox, float(lon), float(lat)):
                return True
        except ValueError:
            return True
        start = line.find(_CENTROID, end)
    return False


def _objects(lines: Iterable[str], bbox, info: dict) -> Iterator[dict]:
    """The places of a data file that are inside `bbox`."""
    for line in lines:
        if '"Place"' not in line[:24]:  # {"type":"Place", ...: nearly every line, some after a space
            line = line.strip()
            if not line:
                continue
            head = json.loads(line)
            if head.get("type") == "NominatimDumpFile":
                stamp = head.get("content", {}).get("data_timestamp")
                if stamp and stamp > info.get("data_timestamp", ""):
                    info["data_timestamp"] = stamp
                continue
            if head.get("type") == "CountryInfo":
                for country in head.get("content", []):
                    info.setdefault("countries", {})[str(country.get("country_code", "")).upper()] = country.get("name") or {}
                continue
            if head.get("type") != "Place":
                continue
        elif not _may_be_inside(line, bbox):
            continue
        else:
            head = json.loads(line)
        content = head.get("content")
        for found in content if isinstance(content, list) else [content]:
            centroid = found.get("centroid") if isinstance(found, dict) else None
            if centroid and _in(bbox, centroid[0], centroid[1]):
                yield found


def _words(found: dict, names: dict, address: dict) -> tuple[str, str, str]:
    """What a place is found by: the words of its names (in the site's
    languages too) and of its kind; the ones of its town; and the rest of
    where it is."""
    in_languages = lambda key: (key, *(f"{key}:{lang}" for lang in LANGUAGES))
    name_words = [TYPE_WORDS.get(found.get("osm_value") or "", "")]
    for key in NAME_KEYS:
        name_words += _all(names.get(key))
    for key in in_languages("name")[1:]:
        name_words += _all(names.get(key))
    city_words = [v for key in in_languages("city") for v in _all(address.get(key))]
    more_words = [found.get("postcode") or ""]
    for key in AREA_KEYS:
        for variant in in_languages(key):
            more_words += [v for v in _all(address.get(variant)) if not _NOT_A_VILLAGE.search(v)]
    unique = lambda words: " ".join(dict.fromkeys(w for w in words if w))
    return unique(name_words), unique(city_words), unique(more_words)


def build(lines: Iterable[str], path: str, bbox=BBOX) -> dict:
    """Make the index `path` from the lines of one or several data files
    (Photon's JSON dumps, one after the other). Returns what it holds:
    {"places": ..., "searchable": ..., "addresses": ..., "data_timestamp": ...}."""
    if os.path.exists(path):
        os.remove(path)
    conn = sqlite3.connect(path)
    conn.executescript("PRAGMA journal_mode = OFF; PRAGMA synchronous = OFF; PRAGMA temp_store = FILE;")
    conn.executescript("""
        CREATE TEMP TABLE found_place (
            importance REAL, searchable INTEGER, lat REAL, lon REAL, name TEXT, city TEXT, street TEXT, housenumber TEXT,
            postcode TEXT, country_code TEXT, osm_key TEXT, osm_value TEXT, name_words TEXT, city_words TEXT, more_words TEXT
        );
        CREATE TEMP TABLE found_address (
            cell INTEGER, lat INTEGER, lon INTEGER, street TEXT, postcode TEXT, city TEXT, country_code TEXT, housenumber TEXT
        );
    """)
    info: dict = {}
    places, addresses = [], []
    towns: dict = {}  # (name, country) -> importance
    main_stations: list = []  # the ones the data gives no importance

    def flush():
        conn.executemany("INSERT INTO found_place VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", places)
        conn.executemany("INSERT INTO found_address VALUES (?, ?, ?, ?, ?, ?, ?, ?)", addresses)
        places.clear()
        addresses.clear()

    for found in _objects(lines, bbox, info):
        lon, lat = found["centroid"][0], found["centroid"][1]
        names = found.get("name") if isinstance(found.get("name"), dict) else {}
        address = found.get("address") if isinstance(found.get("address"), dict) else {}
        key, value = found.get("osm_key") or "", found.get("osm_value") or ""
        name = _first(names.get("name")) or next((n for n in (_first(names.get(k)) for k in NAME_KEYS[1:]) if n), None)
        street, city = _first(address.get("street")), _first(address.get("city"))
        housenumber, postcode = _first(found.get("housenumber")), _first(found.get("postcode"))
        country = (found.get("country_code") or "").upper()
        searchable = key not in SKIPPED_KEYS and (key != "railway" or value in RAILWAY_VALUES)
        if key == "place" and value in TOWNS and name:
            towns[(name, country)] = max(towns.get((name, country), 0.0), float(found.get("importance") or 0.0))
        if name and (searchable or (key, value) in STOPS):
            importance = float(found.get("importance") or 0.0) + TYPE_BONUS.get((key, value), 0.0)
            row = (importance, int(searchable), lat, lon, name, city, street, housenumber, postcode,
                   country, key, value, *_words(found, names, address))
            if (key, value) == ("railway", "station") and name == city and float(found.get("importance") or 0.0) < NO_IMPORTANCE:
                main_stations.append(row)  # until every town has been read
            else:
                places.append(row)
        elif street and housenumber:
            addresses.append((_cell(lat, lon), round(lat * 1e6), round(lon * 1e6), street, postcode, city, country, housenumber))
        if len(places) + len(addresses) >= 50_000:
            flush()
    for importance, *row in main_stations:
        name, country = row[3], row[8]
        places.append((importance + MAIN_STATION_SHARE * towns.get((name, country), 0.0), *row))
    flush()

    conn.executescript(_SCHEMA)
    # The most important first; among equals, the order of the data.
    conn.execute("""
        INSERT INTO place (id, cell, lat, lon, name, city, street, housenumber, postcode, country_code, osm_key, osm_value, importance)
        SELECT row_number() OVER (ORDER BY importance DESC, rowid), 0, lat, lon, name, city, street, housenumber, postcode,
               country_code, osm_key, osm_value, importance
        FROM found_place ORDER BY importance DESC, rowid
    """)
    conn.create_function("cell_of", 2, _cell, deterministic=True)
    conn.execute("UPDATE place SET cell = cell_of(lat, lon)")
    conn.execute("""
        INSERT INTO place_words (rowid, name, city, more)
        SELECT n, name_words, city_words, more_words
        FROM (SELECT row_number() OVER (ORDER BY importance DESC, rowid) AS n, searchable, name_words, city_words, more_words
              FROM found_place)
        WHERE searchable ORDER BY n
    """)
    conn.execute("INSERT INTO place_words (place_words) VALUES ('optimize')")
    conn.execute("""
        INSERT INTO street (name, postcode, city, country_code)
        SELECT DISTINCT street, postcode, city, country_code FROM found_address ORDER BY country_code, city, street
    """)
    conn.execute("CREATE TEMP TABLE street_id AS SELECT id, name, postcode, city, country_code FROM street")
    conn.execute("CREATE INDEX temp.street_id_key ON street_id (name, postcode, city, country_code)")
    conn.execute("""
        INSERT INTO address (cell, n, lat, lon, street, housenumber)
        SELECT a.cell, row_number() OVER (PARTITION BY a.cell ORDER BY a.lat, a.lon, a.rowid), a.lat, a.lon, s.id, a.housenumber
        FROM found_address a
        JOIN street_id s ON s.name = a.street AND s.postcode IS a.postcode AND s.city IS a.city AND s.country_code IS a.country_code
        ORDER BY a.cell
    """)
    counts = {
        "places": conn.execute("SELECT count(*) FROM place").fetchone()[0],
        "searchable": conn.execute("SELECT count(*) FROM found_place WHERE searchable").fetchone()[0],
        "addresses": conn.execute("SELECT count(*) FROM address").fetchone()[0],
        "data_timestamp": info.get("data_timestamp", ""),
    }
    rows = [("schema", str(SCHEMA_VERSION)), ("bbox", json.dumps(list(bbox))), *((k, str(v)) for k, v in counts.items())]
    for code, names in info.get("countries", {}).items():
        used = conn.execute("SELECT 1 FROM place WHERE country_code = ? LIMIT 1", (code,)).fetchone()
        if used:
            rows.append((f"country:{code}", json.dumps({k: v for k, v in names.items() if k == "name" or k[5:] in LANGUAGES}, ensure_ascii=False)))
    conn.executemany("INSERT INTO info VALUES (?, ?)", rows)
    conn.commit()
    conn.execute("VACUUM")
    conn.close()
    return counts


# ---------------------------------------------------------------------
# Reading it
# ---------------------------------------------------------------------
# A search reads this many of the most important matches, then orders them.
CANDIDATES = 200
# And this many of the ones around the point the map is looking at, when
# there were more matches than it read.
NEARBY = 100
NEARBY_DEGREES = 0.3
# What being near that point is worth, in importance: 0.1 at the point,
# half of it 5 km away. Enough to order two shops of a chain, never enough
# to put a kiosk before the main station.
NEAR_BONUS = 0.1
NEAR_KM = 5.0
# Words that say nothing about a place ("gare de lausanne", "restaurant zur
# post"): left out, except the last one, which may be a word being typed
# ("kunsthaus zur", on the way to Zürich).
SMALL_WORDS = frozenset(
    "de du des la le les au aux et en sur di del della delle dei da al e am im an in auf zum zur der die das den und bei von the of".split()
)
MAX_WORDS = 8
MAX_WORD_LENGTH = 40

CACHE_KB = 512

_local = threading.local()
_missing_said = False


def db_path() -> str:
    return os.environ.get(DB_ENV) or DEFAULT_DB


def available() -> bool:
    """Whether there is an index to read. Without one (a developer's
    machine, an image built without it), the pages get no named places,
    as when the service they asked before was down."""
    global _missing_said
    found = os.path.isfile(db_path())
    if not found and not _missing_said:
        _missing_said = True
        logger.warning("No place index at %s: no named places (docs/place-search.md)", db_path())
    return found


def _conn() -> sqlite3.Connection:
    """This thread's connection to the index, which nothing writes to. A
    newer index takes the place of the file in one move (places_fetch.py):
    the connection is then opened again, on the new one."""
    path = db_path()
    found = os.stat(path)
    file = (path, found.st_ino, found.st_mtime_ns)
    conn = getattr(_local, "conn", None)
    if conn is None or getattr(_local, "file", None) != file:
        if conn is not None:
            conn.close()
        conn = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)
        conn.row_factory = sqlite3.Row
        # Each request thread has a connection: a small cache of its own,
        # the system's file cache does the rest.
        conn.execute(f"PRAGMA cache_size = -{CACHE_KB}")
        _local.conn, _local.file = conn, file
    return conn


def forget() -> None:
    """Close this thread's connection (tests, which change the index)."""
    conn = getattr(_local, "conn", None)
    if conn is not None:
        conn.close()
        _local.conn = None


def info() -> dict:
    return {row["key"]: row["value"] for row in _conn().execute("SELECT key, value FROM info")}


def _km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """The distance between two points near each other."""
    x = math.radians(lon2 - lon1) * math.cos(math.radians((lat1 + lat2) / 2))
    y = math.radians(lat2 - lat1)
    return 6371.0 * math.hypot(x, y)


def typed_words(text: str) -> list[str]:
    """The words of what was typed, as the index is asked for them: without
    single letters ("gare d'annemasse") and small words."""
    words = [w[:MAX_WORD_LENGTH] for w in re.findall(r"\w+", text.lower())][:MAX_WORDS]
    return [w for i, w in enumerate(words) if len(w) > 1 and (w not in SMALL_WORDS or i == len(words) - 1)]


def _country(code: str | None, lang: str, names: dict) -> str | None:
    known = names.get(code or "")
    return (known.get(f"name:{lang}") or known.get("name")) if known else None


def _feature(row, lang: str, countries: dict) -> dict:
    """A place as Photon's API gives it."""
    properties = {
        "name": row["name"], "city": row["city"], "street": row["street"], "housenumber": row["housenumber"],
        "postcode": row["postcode"], "countrycode": row["country_code"], "country": _country(row["country_code"], lang, countries),
        "osm_key": row["osm_key"], "osm_value": row["osm_value"],
    }
    return {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [row["lon"], row["lat"]]},
        "properties": {k: v for k, v in properties.items() if v},
    }


def _countries(conn) -> dict:
    return {row["key"][8:]: json.loads(row["value"]) for row in conn.execute("SELECT key, value FROM info WHERE key LIKE 'country:%'")}


def search(text: str, lat: float | None = None, lon: float | None = None, limit: int = 12, lang: str = "") -> dict:
    """The places a visitor is typing the name of: each word starts a word
    of the place's names or kind, then also of its town, then of anything
    known about it (this module's description). In each of the three, the
    important places and the ones near (lat, lon) first."""
    words = typed_words(text)
    if not words:
        return {"type": "FeatureCollection", "features": []}
    conn = _conn()
    every_word = "(" + " AND ".join(f'"{w}"*' for w in words) + ")"
    near = lat is not None and lon is not None
    box = (lat - NEARBY_DEGREES, lat + NEARBY_DEGREES, lon - NEARBY_DEGREES, lon + NEARBY_DEGREES) if near else None

    def matches(expression: str) -> list:
        rows = conn.execute(
            "SELECT p.* FROM place_words w JOIN place p ON p.id = w.rowid WHERE place_words MATCH ? ORDER BY w.rowid LIMIT ?",
            (expression, CANDIDATES),
        ).fetchall()
        if box and len(rows) == CANDIDATES:  # there are more: the ones around the point too
            rows += conn.execute(
                "SELECT p.* FROM place_words w JOIN place p ON p.id = w.rowid WHERE place_words MATCH ?"
                " AND p.lat BETWEEN ? AND ? AND p.lon BETWEEN ? AND ? ORDER BY w.rowid LIMIT ?",
                (expression, *box, NEARBY),
            ).fetchall()
        return rows

    def order(row) -> tuple:
        bonus = NEAR_BONUS / (1 + _km(lat, lon, row["lat"], row["lon"]) / NEAR_KM) if near else 0.0
        return -(row["importance"] + bonus), row["id"]

    # A place is often several objects of the map (a station: its point,
    # its building, its stops): the first of a name in a town stands for all.
    found: dict[tuple, sqlite3.Row] = {}
    for where in ("name : ", "{name city} : ", ""):
        for row in sorted(matches(where + every_word), key=order):
            found.setdefault((row["name"], row["city"]), row)
        if len(found) >= limit:
            break
    countries = _countries(conn)
    return {"type": "FeatureCollection", "features": [_feature(row, lang, countries) for row in list(found.values())[:limit]]}


# What a lookup of a point gives at most: named places, and addresses.
AT_PLACES = 9
AT_ADDRESSES = 3
MAX_RADIUS_M = 1000.0


def at(lat: float, lon: float, radius_m: float = 100.0, lang: str = "") -> dict:
    """The named places (stops included) and the addresses within
    `radius_m` of a point, the nearest first."""
    radius_km = min(max(radius_m, 1.0), MAX_RADIUS_M) / 1000.0
    conn = _conn()
    dlat = radius_km / 111.2
    dlon = radius_km / (111.2 * math.cos(math.radians(lat)))
    column_from, column_to = int((lon - dlon) / CELL), int((lon + dlon) / CELL)
    ranges = [(row * _COLUMNS + column_from, row * _COLUMNS + column_to)
              for row in range(int((lat - dlat) / CELL), int((lat + dlat) / CELL) + 1)]

    named, addresses = [], []
    for first, last in ranges:
        for row in conn.execute("SELECT * FROM place WHERE cell BETWEEN ? AND ?", (first, last)):
            km = _km(lat, lon, row["lat"], row["lon"])
            if km <= radius_km:
                named.append((km, row["id"], row))
        for row in conn.execute(
            "SELECT a.lat / 1e6 AS lat, a.lon / 1e6 AS lon, a.housenumber, s.name AS street, s.postcode, s.city, s.country_code,"
            " NULL AS name, 'building' AS osm_key, 'yes' AS osm_value"
            " FROM address a JOIN street s ON s.id = a.street WHERE a.cell BETWEEN ? AND ?", (first, last),
        ):
            km = _km(lat, lon, row["lat"], row["lon"])
            if km <= radius_km:
                addresses.append((km, len(addresses), row))
    countries = _countries(conn)
    nearest = sorted(named)[:AT_PLACES] + sorted(addresses)[:AT_ADDRESSES]
    return {"type": "FeatureCollection", "features": [_feature(row, lang, countries) for _, _, row in sorted(nearest)]}


# ---------------------------------------------------------------------
# From the command line
# ---------------------------------------------------------------------
def _lines(paths: list[str]) -> Iterator[str]:
    """The lines of the data files, or of the standard input without any.
    A ".zst" file is unpacked here where Python can (3.14)."""
    if not paths:
        yield from sys.stdin
        return
    for path in paths:
        if path.endswith(".zst"):
            from compression import zstd

            with zstd.open(path, "rt", encoding="utf-8") as f:
                yield from f
        else:
            with open(path, encoding="utf-8") as f:
                yield from f


# What the command line shows of a place found: its public address in
# OpenStreetMap.
_SHOWN = ("name", "street", "housenumber", "postcode", "city", "countrycode")


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[0] == "build":
        print(json.dumps(build(_lines(argv[2:]), argv[1])))
        return 0
    if len(argv) >= 3 and argv[0] in ("search", "at"):
        os.environ[DB_ENV] = argv[1]
        answer = search(" ".join(argv[2:])) if argv[0] == "search" else at(float(argv[2]), float(argv[3]), float(argv[4]) if len(argv) > 4 else 100.0)
        for feature in answer["features"]:
            p = feature["properties"]
            shown = [str(p[field]) for field in _SHOWN if p.get(field)]
            print(", ".join([*shown, f"{p['osm_key']}={p['osm_value']}"]))
        return 0
    print("usage: places.py build <index> [data files...] | search <index> <words...> | at <index> <lat> <lon> [metres]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
