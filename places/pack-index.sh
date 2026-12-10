#!/usr/bin/env bash
# Packs an index of named places (backend/places.py) as it is published
# (docs/place-search.md, "How the index reaches the server"): the two files
# backend/places_fetch.py asks for.
#
#   places/pack-index.sh <index file> <folder>
#
# Writes to the folder, N being the index's layout (places.SCHEMA_VERSION):
#   places-vN.db.zst   the index, compressed
#   places-vN.json     its SHA-256 and size as packed, its size unpacked,
#                      the places it holds and the date of their data
# and prints a line of Markdown about them. Needs zstd and python3.
set -euo pipefail

INDEX=${1:?usage: places/pack-index.sh <index file> <folder>}
FOLDER=${2:?usage: places/pack-index.sh <index file> <folder>}
HERE=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$FOLDER"

SCHEMA=$(PYTHONPATH="$HERE/../backend" python3 -c 'import places; print(places.SCHEMA_VERSION)')
PACKED="$FOLDER/places-v$SCHEMA.db.zst"
# Level 19 with its usual window (8 MB): what Python's zstd unpacks in
# pieces without more memory than that.
zstd -19 -T0 -q -f "$INDEX" -o "$PACKED"

PYTHONPATH="$HERE/../backend" python3 - "$INDEX" "$PACKED" > "$FOLDER/places-v$SCHEMA.json" <<'PYTHON'
import hashlib, json, os, sqlite3, sys

import places

index, packed = sys.argv[1], sys.argv[2]
conn = sqlite3.connect(f"file:{index}?mode=ro", uri=True)
info = dict(conn.execute("SELECT key, value FROM info"))
assert info["schema"] == str(places.SCHEMA_VERSION), info["schema"]
digest = hashlib.sha256()
with open(packed, "rb") as f:
    while chunk := f.read(1024 * 1024):
        digest.update(chunk)
print(json.dumps({
    "schema": places.SCHEMA_VERSION,
    "sha256": digest.hexdigest(),
    "bytes": os.path.getsize(packed),
    "index_bytes": os.path.getsize(index),
    "places": conn.execute("SELECT count(*) FROM place").fetchone()[0],
    "data_timestamp": info.get("data_timestamp", ""),
}, indent=2))
PYTHON

echo "Packed: $(du -m "$PACKED" | cut -f1) MB (\`$(basename "$PACKED")\`, zstd -19), described by \`places-v$SCHEMA.json\`."
