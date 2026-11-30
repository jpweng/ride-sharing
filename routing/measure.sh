#!/usr/bin/env bash
# Measures a routing image built by routing/build.sh: start-up time, memory
# and latency of the queries the app makes, served three ways:
#   in RAM      osrm-routed's default, data loaded into its own memory
#   mmap        --mmap: data files mapped, read through the page cache
#   mmap, 256M  --mmap in a container limited to 256 MB, as on a small server
# and, for routes on foot (PROFILE=foot), in 128 MB too: next to the car's
# routes, that is about what the server has left.
#
# The queries: routes between town centres all over the country (on foot:
# walks of 1, 2 and 4 km from each of them), two rounds; then a table per
# town, how far it is from the points around it, as a search asks for the
# drives that pass near a place (backend/road_gaps.py).
#
#   routing/measure.sh <image>   (appends a Markdown table to $REPORT)
#
# "anon" is the server's own memory, "file" the page cache of the mapped
# data (the kernel can drop it under memory pressure and read it again).
# The machine's page cache is emptied before each start (it needs sudo):
# the build has just read every file, and pages somebody else read first
# don't count against the container, so that its limit would limit nothing.
set -euo pipefail

IMAGE=${1:?usage: routing/measure.sh <image>}
HERE=$(cd "$(dirname "$0")" && pwd)
REPORT=${REPORT:-$HERE/.work/report.md}
PORT=5099
NAME=osrm-measure

# Town centres all over the country, (lon,lat): every ordered pair is a query.
PLACES=(
  6.1432,46.2044 6.6323,46.5197 6.6411,46.7785 6.9107,46.4312 7.1619,46.8065 7.3606,46.2331
  7.9876,46.3159 6.9293,46.9900 7.3445,47.3649 7.2467,47.1368 7.4474,46.9480 7.6280,46.7580
  7.8632,46.6863 7.9033,47.3500 7.5886,47.5596 8.3093,47.0502 8.5155,47.1662 8.5417,47.3769
  8.7237,47.4988 8.6349,47.6973 9.3767,47.4245 9.5320,46.8508 8.9511,46.0037 9.0244,46.1946
  8.7943,46.1670 9.8355,46.4908 10.2369,46.6283
)

mem_stat() { docker exec "$NAME" sh -c 'grep -E "^(anon|file) " /sys/fs/cgroup/memory.stat' | awk '{printf "%s %d MB, ", $1, $2 / 1048576}'; }

route_pairs() {
  # Prints "from;to" for each route query. By car: every ordered pair of
  # PLACES. On foot: from each place to 1, 2 and 4 km north, east, south and
  # west of it.
  local a b
  if [ "$PROFILE" = foot ]; then
    printf '%s\n' "${PLACES[@]}" | awk -F, '{
      for (km = 1; km <= 4; km *= 2) {
        dlat = km / 111.2; dlon = km / (111.2 * cos($2 * 3.14159265 / 180))
        printf "%s,%s;%.5f,%.5f\n", $1, $2, $1, $2 + dlat
        printf "%s,%s;%.5f,%.5f\n", $1, $2, $1 + dlon, $2
        printf "%s,%s;%.5f,%.5f\n", $1, $2, $1, $2 - dlat
        printf "%s,%s;%.5f,%.5f\n", $1, $2, $1 - dlon, $2
      }
    }'
    return
  fi
  for a in "${PLACES[@]}"; do
    for b in "${PLACES[@]}"; do
      [ "$a" = "$b" ] || echo "$a;$b"
    done
  done
}

queries() {
  # Prints "<HTTP status> <latency in ms>" for each query, one per line.
  # (The profile in the URL is a name only: the data decides what is routed.)
  local pair
  for pair in $(route_pairs); do
    curl -sS -o /dev/null -w '%{http_code} %{time_total}\n' \
      "http://localhost:$PORT/route/v1/driving/$pair?overview=full&geometries=geojson" \
      | awk '{printf "%s %d\n", $1, $2 * 1000}' || echo "000 0"
  done
}

tables() {
  # One table query per place: how far it is, by road, from TABLE_POINTS
  # points spread within TABLE_KM of it. Prints as queries() does.
  local place points
  for place in "${PLACES[@]}"; do
    points=$(awk -F, -v n="$TABLE_POINTS" -v km="$TABLE_KM" '{
      for (i = 0; i < n; i++) {
        angle = i * 2.39996; r = km * sqrt((i + 0.5) / n)
        printf "%.5f,%.5f;", $1 + r * sin(angle) / (111.2 * cos($2 * 3.14159265 / 180)), $2 + r * cos(angle) / 111.2
      }
    }' <<< "$place")
    curl -sS -o /dev/null -w '%{http_code} %{time_total}\n' \
      "http://localhost:$PORT/table/v1/driving/$points$place?sources=$(seq -s ';' 0 $((TABLE_POINTS - 1)))&destinations=$TABLE_POINTS&annotations=duration,distance" \
      | awk '{printf "%s %d\n", $1, $2 * 1000}' || echo "000 0"
  done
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

CACHE_EMPTIED=yes
empty_page_cache() {
  sync
  sudo -n sh -c 'echo 3 > /proc/sys/vm/drop_caches' 2> /dev/null || CACHE_EMPTIED="no (no sudo): the limits below don't count the data read"
}

run() {
  local label=$1; shift
  docker rm -f "$NAME" > /dev/null 2>&1 || true
  empty_page_cache
  local start ready
  start=$(date +%s%N)
  docker run -d --name "$NAME" -p "$PORT:5000" "$@" > /dev/null
  local up=""
  for _ in $(seq 1 900); do
    if curl -fs -o /dev/null "http://localhost:$PORT/route/v1/driving/7.4474,46.9480;7.4500,46.9500"; then up=1; break; fi
    [ "$(docker inspect -f '{{.State.Running}}' "$NAME")" = true ] || break
    sleep 0.2
  done
  ready=$(( ($(date +%s%N) - start) / 1000000 ))
  if [ -z "$up" ]; then
    echo "| $label | never ready: $(docker inspect -f 'exit {{.State.ExitCode}}, OOM-killed {{.State.OOMKilled}}' "$NAME") | | | | |" >> "$REPORT"
    docker logs "$NAME" 2>&1 | tail -20 >&2
    docker rm -f "$NAME" > /dev/null
    return
  fi
  local cold warm table
  cold=$(queries | summary)
  warm=$(queries | summary)
  table=$(tables | summary)
  echo "| $label | $ready ms | $(mem_stat || echo "container gone: ")$(docker inspect -f 'OOM-killed: {{.State.OOMKilled}}' "$NAME") | $cold | $warm | $table |" >> "$REPORT"
  docker logs "$NAME" 2>&1 | tail -5 >&2
  docker rm -f "$NAME" > /dev/null
}

ALGO=$(docker image inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$IMAGE" | sed -n 's/^OSRM_ALGORITHM=//p')
PROFILE=$(docker image inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$IMAGE" | sed -n 's/^OSRM_PROFILE=//p')
PROFILE=${PROFILE:-car}
# A table as a search asks for it. By car: 16 places, each from 6 points of
# a route, within 10 km (backend/road_gaps.py). On foot: a search's 20
# drop-offs, within a walk of the destination.
if [ "$PROFILE" = foot ]; then TABLE_POINTS=20 TABLE_KM=4; else TABLE_POINTS=96 TABLE_KM=10; fi

{
  echo
  echo "| Served | Ready after | Memory after the queries | First round (cold) | Second round (warm) | Tables ($TABLE_POINTS points within $TABLE_KM km, to one) |"
  echo "|---|---|---|---|---|---|"
} >> "$REPORT"
# The data path first: --disable-feature-dataset takes several values.
ARGS=(/data/switzerland.osrm --algorithm "$ALGO" --port 5000 --threads 2)
MMAP=(--mmap --disable-feature-dataset ROUTE_STEPS)
echo "Data in the image:" >&2
docker run --rm "$IMAGE" ls -l /data >&2
run "in RAM" "$IMAGE" osrm-routed "${ARGS[@]}"
# DATA_DIR (optional): the same files from the host, not from the image.
if [ -n "${DATA_DIR:-}" ]; then
  run "in RAM, data bind-mounted" -v "$(cd "$DATA_DIR" && pwd):/data:ro" "$IMAGE" osrm-routed "${ARGS[@]}"
fi
run "mmap" "$IMAGE" osrm-routed "${ARGS[@]}" "${MMAP[@]}"
run "mmap, 256M" --memory 256m --memory-swap 256m "$IMAGE" osrm-routed "${ARGS[@]}" "${MMAP[@]}"
if [ "$PROFILE" = foot ]; then
  run "mmap, 128M" --memory 128m --memory-swap 128m "$IMAGE" osrm-routed "${ARGS[@]}" "${MMAP[@]}"
fi

# deploy/compose.yaml's healthcheck, against the image: the deploy waits on it.
docker rm -f "$NAME" > /dev/null 2>&1 || true
docker run -d --name "$NAME" "$IMAGE" osrm-routed "${ARGS[@]}" "${MMAP[@]}" > /dev/null
HEALTH=failing
for _ in $(seq 1 60); do
  if docker exec "$NAME" bash -c "exec 3<>/dev/tcp/127.0.0.1/5000 &&
      printf 'GET /route/v1/driving/7.4474,46.9480;7.4500,46.9500 HTTP/1.1\r\nHost: osrm\r\nConnection: close\r\n\r\n' >&3 &&
      grep -q '\"code\":\"Ok\"' <&3" 2> /dev/null; then
    HEALTH=passing
    break
  fi
  sleep 1
done
docker rm -f "$NAME" > /dev/null
printf '\nPage cache emptied before each start: %s\n' "$CACHE_EMPTIED" >> "$REPORT"
printf '\nCompose healthcheck: %s\n' "$HEALTH" >> "$REPORT"
cat "$REPORT"
[ "$HEALTH" = passing ]
