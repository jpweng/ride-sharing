"""
Measures an index of named places (backend/places.py) built by
places/build-index.sh: the time the pages' questions take, and what a few
of them find, as Markdown tables.

    python3 places/measure-index.py <index file> >> report.md

The questions are the ones of frontend/app.js: a search for each word as a
visitor types it, from its second letter on, and lookups of what is at a
point clicked on the map, in town centres all over the country.
"""
import os
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import places

TYPED = [
    "kunsthaus zürich", "bahnhof bern", "hotel schweizerhof", "migros lausanne", "epfl", "gare de genève", "ospedale lugano",
    "flughafen zürich", "restaurant kreuz", "coop basel", "stade de la tuilière", "universität st. gallen", "inselspital",
    "zermatt bahnhof", "piazza grande locarno", "technorama", "schule", "café de la gare", "hb zürich",
]
CENTRES = [
    (46.2044, 6.1432), (46.5197, 6.6323), (46.7785, 6.6411), (46.4312, 6.9107), (46.8065, 7.1619), (46.2331, 7.3606),
    (46.3159, 7.9876), (46.9900, 6.9293), (47.3649, 7.3445), (47.1368, 7.2467), (46.9480, 7.4474), (46.7580, 7.6280),
    (46.6863, 7.8632), (47.3500, 7.9033), (47.5596, 7.5886), (47.0502, 8.3093), (47.1662, 8.5155), (47.3769, 8.5417),
    (47.4988, 8.7237), (47.6973, 8.6349), (47.4245, 9.3767), (46.8508, 9.5320), (46.0037, 8.9511), (46.1946, 9.0244),
    (46.1670, 8.7943), (46.4908, 9.8355), (46.6283, 10.2369),
]
# The last ones are across the border, inside the box the index covers.
SHOWN = [
    "kunsthaus", "zürich hb", "bahnhof bern", "hotel bern", "epfl", "gare de lau", "migros", "ospedale civico", "technorama",
    "vaduz post", "konstanz bahnhof", "gare d'annemasse", "como san giovanni", "bregenz bahnhof", "lörrach", "saint-louis gare",
]


def timed(ask) -> float:
    start = time.perf_counter()
    ask()
    return (time.perf_counter() - start) * 1000


def summary(ms: list[float]) -> str:
    ms = sorted(ms)
    return f"{len(ms)} | {statistics.mean(ms):.1f} ms | {ms[len(ms) // 2]:.1f} ms | {ms[int(len(ms) * 0.95)]:.1f} ms | {ms[-1]:.1f} ms"


def main(path: str) -> None:
    os.environ[places.DB_ENV] = path
    typed = [words[:n] for words in TYPED for n in range(2, len(words) + 1) if not words[:n].endswith(" ")]
    searches = [timed(lambda: places.search(text, lat=lat, lon=lon)) for i, text in enumerate(typed) for lat, lon in [CENTRES[i % len(CENTRES)]]]
    lookups = [timed(lambda: places.at(lat, lon, radius)) for lat, lon in CENTRES for radius in (40, 300)]
    print("\n| Question | Asked | Mean | p50 | p95 | Max |\n|---|---|---|---|---|---|")
    print(f"| A search, a letter at a time | {summary(searches)} |")
    print(f"| What is at a point | {summary(lookups)} |")
    print("\n| Typed | Found first |\n|---|---|")
    for text in SHOWN:
        names = []
        for feature in places.search(text, lat=46.8, lon=8.2)["features"][:3]:
            p = feature["properties"]
            names.append(f"{p['name']}, {p.get('city', '?')} ({p.get('countrycode', '?')}, {p['osm_key']}={p['osm_value']})")
        print(f"| {text} | {'; '.join(names) or 'nothing'} |")


if __name__ == "__main__":
    main(sys.argv[1])
