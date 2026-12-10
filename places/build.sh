#!/usr/bin/env bash
# Builds the place search image: Photon (komoot's open-source search on
# OpenStreetMap data, https://github.com/komoot/photon) with the places of
# Switzerland and Liechtenstein, imported here from the weekly data file
# GraphHopper publishes for it.
#
#   places/build.sh <image name, without tag>
#
# Prints the built image (name:tag, the tag being the data's date and
# Photon's version) on stdout as its last line, and writes a Markdown report
# of the import's time and peak memory to $WORK_DIR/report.md. Needs Docker,
# curl and zstd.
#
# Environment (all optional):
#   DUMP_URL   the data file (default: Switzerland and Liechtenstein)
#   WORK_DIR   scratch directory (default: places/.work, gitignored)
set -euo pipefail

# The Photon release that imports the data and serves it, and the Java it
# runs on (Photon needs Java 21 or later). Pinned by checksum and digest.
PHOTON_VERSION=1.3.0
PHOTON_SHA256=a89707c0045e4807b2a1180e132e68e108d998709f48b6c94b98a6e281f571a5
JAVA_IMAGE="eclipse-temurin:21-jre@sha256:deee19a121792ea973a52def16ed7c845f981a594df0d6a2720023b0d1ea256b"

IMAGE_NAME=${1:?usage: places/build.sh <image name>}
DUMP_URL=${DUMP_URL:-https://download1.graphhopper.com/public/europe/switzerland-liechtenstein/photon-dump-switzerland-liechtenstein-1.0-latest.jsonl.zst}
HERE=$(cd "$(dirname "$0")" && pwd)
WORK_DIR=${WORK_DIR:-$HERE/.work}
CONTEXT="$WORK_DIR/context"
REPORT="$WORK_DIR/report.md"

rm -rf "$CONTEXT" "$WORK_DIR/dump.jsonl" "$WORK_DIR/dump.jsonl.zst"
mkdir -p "$CONTEXT"

curl -fsSL --retry 3 -o "$CONTEXT/photon.jar" \
  "https://github.com/komoot/photon/releases/download/$PHOTON_VERSION/photon-$PHOTON_VERSION.jar"
echo "$PHOTON_SHA256  $CONTEXT/photon.jar" | sha256sum -c - >&2

# "-latest" is replaced every week: the day it was last changed tags the image.
MODIFIED=$(curl -fsSIL "$DUMP_URL" | tr -d '\r' | sed -n 's/^[Ll]ast-[Mm]odified: //p' | tail -1)
DATA_DATE=$(date -u -d "${MODIFIED:-now}" +%y%m%d)
echo "Data file: $DUMP_URL ($MODIFIED)" >&2
curl -fsSL --retry 3 -o "$WORK_DIR/dump.jsonl.zst" "$DUMP_URL"
EXPECTED_MD5=$(curl -fsSL --retry 3 "$DUMP_URL.md5" | cut -d' ' -f1)
echo "$EXPECTED_MD5  $WORK_DIR/dump.jsonl.zst" | md5sum -c - >&2
DUMP_MB=$(du -m "$WORK_DIR/dump.jsonl.zst" | cut -f1)
zstd -d -q --rm "$WORK_DIR/dump.jsonl.zst" -o "$WORK_DIR/dump.jsonl"
PLACES=$(wc -l < "$WORK_DIR/dump.jsonl")

docker pull --quiet "$JAVA_IMAGE" >&2

{
  echo "### Place search data: Photon $PHOTON_VERSION, data of $DATA_DATE"
  echo
  echo "Java image: \`${JAVA_IMAGE%@*}\`, runner: $(nproc) CPUs, $(free -g | awk '/Mem:/ {print $2}') GB RAM, $(uname -m)"
  echo
  echo "Data file: $(basename "$DUMP_URL"), $DUMP_MB MB compressed, $(du -m "$WORK_DIR/dump.jsonl" | cut -f1) MB unpacked, $PLACES lines"
  echo
  echo "| Step | Time | Peak RSS | Peak cgroup memory (incl. page cache) |"
  echo "|---|---|---|---|"
} > "$REPORT"

# The import, in a container, as the calling user (the database's files are
# then this user's): its time and peak memory go to the report. Peak RSS is
# Java's own (VmHWM, sampled every second); the cgroup's peak is the
# container's memory as the kernel counts it, page cache included.
START=$(date +%s)
OUT=$(docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp \
  -v "$CONTEXT:/photon" -v "$WORK_DIR/dump.jsonl:/dump.jsonl:ro" -w /photon "$JAVA_IMAGE" bash -c '
    java -jar photon.jar import -import-file /dump.jsonl >&2 &
    pid=$!
    hwm=0
    while kill -0 $pid 2> /dev/null; do
      kb=$(awk "/VmHWM/ {print \$2}" /proc/$pid/status 2> /dev/null || echo 0)
      [ "${kb:-0}" -gt "$hwm" ] && hwm=$kb
      sleep 1
    done
    wait $pid
    echo "$((hwm / 1024)) $(( $(cat /sys/fs/cgroup/memory.peak 2> /dev/null || echo 0) / 1048576 ))"
  ')
END=$(date +%s)
read -r RSS_MB PEAK_MB <<< "$OUT"
echo "| photon import | $((END - START)) s | $RSS_MB MB | $PEAK_MB MB |" >> "$REPORT"
rm "$WORK_DIR/dump.jsonl"
[ -d "$CONTEXT/photon_data" ] || { echo "The import left no database in $CONTEXT" >&2; exit 1; }
# The import's lock files: the server makes its own. Kept in the image,
# they are files of a read-only layer, which the server can't lock (Lucene:
# "Underlying file changed by an external force").
find "$CONTEXT/photon_data" -name '*.lock' -print -delete >&2

TAG="$DATA_DATE-$PHOTON_VERSION"
IMAGE="$IMAGE_NAME:$TAG"
docker build --quiet -t "$IMAGE" -f "$HERE/Dockerfile" \
  --build-arg JAVA_IMAGE="$JAVA_IMAGE" \
  --label "org.opencontainers.image.source=$DUMP_URL" "$CONTEXT" >&2

{
  echo
  echo "Database: $(du -sm "$CONTEXT/photon_data" | cut -f1) MB. Photon's jar: $(du -m "$CONTEXT/photon.jar" | cut -f1) MB. Image: $(docker image inspect -f '{{.Size}}' "$IMAGE" | awk '{printf "%d", $1 / 1048576}') MB uncompressed."
} >> "$REPORT"
cat "$REPORT" >&2
echo "$IMAGE"
