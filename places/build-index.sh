#!/usr/bin/env bash
# Builds the index of named places (backend/places.py, docs/place-search.md)
# from the data files GraphHopper publishes every week for Photon:
# OpenStreetMap's places, a country a file. The index keeps what is inside
# the box the pages search (places.BBOX): Switzerland and Liechtenstein
# whole, and a strip of their neighbours.
#
#   places/build-index.sh <index file>
#
# Writes a Markdown report (what the index holds, its size, the time and
# memory it took) to $WORK_DIR/report.md. Needs curl, zstd and python3; a
# few GB of disk for the largest file while it is read, 100 MB of memory.
#
# Environment (all optional):
#   REGIONS    the files to read, by their name on the download server
#   WORK_DIR   scratch directory (default: places/.work, gitignored)
set -euo pipefail

INDEX=${1:?usage: places/build-index.sh <index file>}
REGIONS=${REGIONS:-switzerland-liechtenstein germany france-monacco italy austria}
SERVER=https://download1.graphhopper.com/public/europe
HERE=$(cd "$(dirname "$0")" && pwd)
WORK_DIR=${WORK_DIR:-$HERE/.work}
REPORT="$WORK_DIR/report.md"
mkdir -p "$WORK_DIR"

# One file after the other, each checked against its MD5 before it is read
# and deleted after: the index is made from all their lines.
lines() {
  local region url file expected
  for region in $REGIONS; do
    url="$SERVER/$region/photon-dump-$region-1.0-latest.jsonl.zst"
    file="$WORK_DIR/$region.jsonl.zst"
    echo "Reading $url" >&2
    curl -fsSL --retry 3 -o "$file" "$url"
    expected=$(curl -fsSL --retry 3 "$url.md5" | cut -d' ' -f1)
    echo "$expected  $file" | md5sum -c - >&2
    echo "| $region | $(du -m "$file" | cut -f1) MB |" >> "$WORK_DIR/files.md"
    zstd -dc "$file"
    rm "$file"
  done
}

rm -f "$WORK_DIR/files.md"
START=$(date +%s)
# GNU time, where there is one, for the builder's peak memory.
MEASURED=()
if [ -x /usr/bin/time ]; then MEASURED=(/usr/bin/time -f '%M' -o "$WORK_DIR/peak_kb"); fi
echo 0 > "$WORK_DIR/peak_kb"
COUNTS=$(lines | "${MEASURED[@]}" python3 "$HERE/../backend/places.py" build "$INDEX")
END=$(date +%s)

{
  echo "### Place index"
  echo
  echo "| Data file | Compressed |"
  echo "|---|---|"
  cat "$WORK_DIR/files.md"
  echo
  echo "Holds: \`$COUNTS\`"
  echo
  echo "Index: $(du -m "$INDEX" | cut -f1) MB, $(zstd -19 -T0 -c "$INDEX" | wc -c | awk '{printf "%d", $1 / 1048576}') MB compressed (zstd -19)."
  echo "Built in $((END - START)) s, downloads included; the builder's peak memory: $(( $(cat "$WORK_DIR/peak_kb") / 1024 )) MB."
} > "$REPORT"
cat "$REPORT" >&2
