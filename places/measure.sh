#!/usr/bin/env bash
# Measures a place search image built by places/build.sh: start-up time,
# memory, and latency of the requests the site's pages make, with several
# sizes of Java heap in containers of several sizes: what the limit leaves
# beyond Java's own memory is the page cache the index is read through.
# The machine's page cache is emptied before each start (it needs sudo), so
# that the first round reads the index from the disk, as after a restart of
# the server, and what is read counts as the container's.
#
#   places/measure.sh <image>   (appends Markdown tables to $REPORT)
#
# "anon" is the server's own memory (the heap and the rest of Java), "file"
# the page cache of the index's files (the kernel can drop it under memory
# pressure and read it again).
set -euo pipefail

IMAGE=${1:?usage: places/measure.sh <image>}
HERE=$(cd "$(dirname "$0")" && pwd)
WORK_DIR=${WORK_DIR:-$HERE/.work}
REPORT=${REPORT:-$WORK_DIR/report.md}
PORT=2399
NAME=photon-measure
SEARCHES="$WORK_DIR/searches.txt"
LOOKUPS="$WORK_DIR/lookups.txt"
mkdir -p "$WORK_DIR"

# The requests, as frontend/app.js makes them. A search for each word as a
# visitor types it, from its third letter on (searchPhoton); a lookup of
# what is at a point clicked on the map, in town centres all over the
# country (placesAt).
python3 - "$SEARCHES" "$LOOKUPS" <<'PY'
import sys
from urllib.parse import urlencode

WORDS = [
    "kunsthaus zürich", "bahnhof bern", "hotel schweizerhof", "migros lausanne", "epfl", "gare de genève",
    "ospedale lugano", "flughafen zürich", "restaurant kreuz", "coop basel", "stade de la tuilière",
    "universität st. gallen", "inselspital", "zermatt bahnhof", "piazza grande locarno", "technorama",
]
CENTRES = [
    (6.1432, 46.2044), (6.6323, 46.5197), (6.6411, 46.7785), (6.9107, 46.4312), (7.1619, 46.8065), (7.3606, 46.2331),
    (7.9876, 46.3159), (6.9293, 46.9900), (7.3445, 47.3649), (7.2467, 47.1368), (7.4474, 46.9480), (7.6280, 46.7580),
    (7.8632, 46.6863), (7.9033, 47.3500), (7.5886, 47.5596), (8.3093, 47.0502), (8.5155, 47.1662), (8.5417, 47.3769),
    (8.7237, 47.4988), (8.6349, 47.6973), (9.3767, 47.4245), (9.5320, 46.8508), (8.9511, 46.0037), (9.0244, 46.1946),
    (8.7943, 46.1670), (9.8355, 46.4908), (10.2369, 46.6283),
]
LANGS = ["de", "fr", "en", "default"]
with open(sys.argv[1], "w") as out:
    n = 0
    for words in WORDS:
        for length in range(3, len(words) + 1):
            typed = words[:length]
            if typed.endswith(" "):
                continue
            lon, lat = CENTRES[n % len(CENTRES)]
            out.write("/api/?" + urlencode({"q": typed, "limit": 12, "lang": LANGS[n % 4], "bbox": "5.8,45.7,10.6,47.9",
                                            "lat": f"{lat:.4f}", "lon": f"{lon:.4f}"}) + "\n")
            n += 1
with open(sys.argv[2], "w") as out:
    for n, (lon, lat) in enumerate(CENTRES):
        for radius in ("0.040", "0.300"):
            out.write("/reverse?" + urlencode({"lat": f"{lat:.6f}", "lon": f"{lon:.6f}", "limit": 12, "radius": radius,
                                               "lang": LANGS[n % 4]}) + "\n")
PY
echo "$(wc -l < "$SEARCHES") searches, $(wc -l < "$LOOKUPS") lookups" >&2

mem_stat() { docker exec "$NAME" sh -c 'grep -E "^(anon|file) " /sys/fs/cgroup/memory.stat' | awk '{printf "%s %d MB, ", $1, $2 / 1048576}'; }

# Prints "<HTTP status> <latency in ms>" for each request of a file, one per
# line, asking $2 of them at a time.
ask() {
  xargs -P "$2" -I{} curl -sS -o /dev/null --max-time 30 -w '%{http_code} %{time_total}\n' "http://localhost:$PORT{}" < "$1" 2> /dev/null \
    | awk '{printf "%s %d\n", $1, $2 * 1000}' || true
}

summary() {
  sort -k2 -n | awk '
    $1 != 200 {failed++; next}
    {v[++n] = $2; s += $2}
    END {
      if (n == 0) {printf "all %d failed", failed; exit}
      i50 = int(n * 0.5) + 1; i95 = int(n * 0.95) + 1
      if (i95 > n) i95 = n
      printf "%d ok, %d failed; mean %d ms, p50 %d ms, p95 %d ms, max %d ms", n, failed, s / n, v[i50], v[i95], v[n]
    }'
}

drop_page_cache() {
  sync
  sudo -n sh -c 'echo 3 > /proc/sys/vm/drop_caches' 2> /dev/null || echo "The page cache wasn't emptied: the first round isn't a cold one" >&2
}

# run <label> <heap> <the container's memory limit>
run() {
  local label=$1 heap=$2 limit=$3
  docker rm -f "$NAME" > /dev/null 2>&1 || true
  drop_page_cache
  local start ready
  start=$(date +%s%N)
  docker run -d --name "$NAME" -p "$PORT:2322" --memory "$limit" --memory-swap "$limit" \
    -e JAVA_TOOL_OPTIONS="-Xms$heap -Xmx$heap" "$IMAGE" > /dev/null
  local up=""
  for _ in $(seq 1 900); do
    if curl -fs -o /dev/null --max-time 5 "http://localhost:$PORT/api/?q=Bern&limit=1"; then up=1; break; fi
    [ "$(docker inspect -f '{{.State.Running}}' "$NAME")" = true ] || break
    sleep 0.2
  done
  ready=$(( ($(date +%s%N) - start) / 1000000 ))
  if [ -z "$up" ]; then
    echo "| $label | never ready: $(docker inspect -f 'exit {{.State.ExitCode}}, OOM-killed {{.State.OOMKilled}}' "$NAME") | | | | | |" >> "$REPORT"
    docker logs "$NAME" 2>&1 | tail -30 >&2
    docker rm -f "$NAME" > /dev/null
    return
  fi
  local cold warm lookups busy
  cold=$(ask "$SEARCHES" 1 | summary)
  warm=$(ask "$SEARCHES" 1 | summary)
  lookups=$(ask "$LOOKUPS" 1 | summary)
  busy=$(ask "$SEARCHES" 8 | summary)
  echo "| $label | $ready ms | $(mem_stat || echo "container gone: ")$(docker inspect -f 'OOM-killed: {{.State.OOMKilled}}' "$NAME") | $cold | $warm | $lookups | $busy |" >> "$REPORT"
  docker logs "$NAME" 2>&1 | tail -5 >&2
  docker rm -f "$NAME" > /dev/null
}

{
  echo
  echo "| Heap, in a container of | Ready after | Memory after the requests | Searches, first round (cold) | Searches, second round (warm) | Lookups of a point | Searches, 8 at a time |"
  echo "|---|---|---|---|---|---|---|"
} >> "$REPORT"

run "128 MB, 384 MB" 128m 384m
run "128 MB, 512 MB" 128m 512m
run "256 MB, 512 MB" 256m 512m
run "256 MB, 768 MB" 256m 768m
run "512 MB, 1 GB" 512m 1g
run "512 MB, 1536 MB" 512m 1536m

# What a few searches find, to read: the first three places of each, as the
# site would list them. The last ones are across the border, which the data
# doesn't cover.
docker rm -f "$NAME" > /dev/null 2>&1 || true
docker run -d --name "$NAME" -p "$PORT:2322" -e JAVA_TOOL_OPTIONS="-Xms512m -Xmx512m" "$IMAGE" > /dev/null
FOUND=failing
for _ in $(seq 1 300); do
  if curl -fs -o /dev/null --max-time 5 "http://localhost:$PORT/api/?q=Bern&limit=1"; then FOUND=passing; break; fi
  sleep 0.2
done
{
  echo
  echo "| Typed | Found first |"
  echo "|---|---|"
} >> "$REPORT"
python3 - "$PORT" >> "$REPORT" <<'PY'
import json
import sys
from urllib.parse import urlencode
from urllib.request import urlopen

SKIPPED = {"place", "highway", "boundary", "landuse", "natural", "waterway", "emergency", "power", "man_made"}  # as app.js
for typed in ["kunsthaus", "zürich hb", "epfl", "hotel schweizerhof bern", "migros", "gare de lau", "ospedale civico",
              "technorama", "vaduz post", "konstanz bahnhof", "gare d'annemasse", "como san giovanni"]:
    query = urlencode({"q": typed, "limit": 12, "lang": "de", "bbox": "5.8,45.7,10.6,47.9", "lat": "46.8000", "lon": "8.2000"})
    try:
        with urlopen(f"http://localhost:{sys.argv[1]}/api/?{query}", timeout=30) as answer:
            features = json.load(answer).get("features", [])
    except Exception as e:  # the report says so, the other searches go on
        print(f"| {typed} | failed: {type(e).__name__} |")
        continue
    names = []
    for feature in features:
        p = feature.get("properties", {})
        if not p.get("name") or p.get("osm_key") in SKIPPED:
            continue
        label = f"{p['name']}, {p['city']}" if p.get("city") and p["city"] != p["name"] else p["name"]
        label += f" ({p.get('countrycode', '?')}, {p.get('osm_key')}={p.get('osm_value')})"
        if label not in names:
            names.append(label)
    print(f"| {typed} | {'; '.join(names[:3]) or 'nothing'} |")
PY
docker rm -f "$NAME" > /dev/null
cat "$REPORT"
[ "$FOUND" = passing ]
