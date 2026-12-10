"""
Brings the published index of named places to this machine
(docs/place-search.md, "How the index reaches the server").

The "Places index" workflow publishes the index it built as two files of a
release of this repository:

    places-v1.json     what the index is: its SHA-256 and size as published,
                       its size once unpacked, the places it holds
    places-v1.db.zst   the index itself (places.py), compressed

The number is places.SCHEMA_VERSION: code that reads another layout asks for
other files, so a server never gets an index its code can't read.

    python backend/places_fetch.py [<index file>]

deploy/deploy.sh runs it at each deploy, in the app's image, before the app
starts. It reads the small file, and downloads the index only when it is
another one than the one here: to a file next to it, checked (the SHA-256
announced, the size, a question to the index), then put in its place in one
move, so the app reads the old index or the new one, never half of one.

Nothing here can leave the machine worse off: on any failure (nothing
published yet, GitHub not answering, a wrong file, too little room on the
disk) the index stays as it was and the command says why and ends with 1.
Without an index, the site has no named places (places.available()).
"""
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import time
import urllib.request

import places

# The release the "Places index" workflow publishes to.
SOURCE = "https://github.com/jpweng/ride-sharing/releases/download/places-index"
NAME = f"places-v{places.SCHEMA_VERSION}"

# A connection that says nothing for this long is given up, and so is a
# download that isn't done after that long (it takes seconds).
TIMEOUT_S = 30
DEADLINE_S = 300
# What a published file may weigh at most, whatever it announces.
MAX_DESCRIPTION_BYTES = 64 * 1024
MAX_PACKED_BYTES = 1024**3
MAX_INDEX_BYTES = 4 * 1024**3
# Room left on the disk once the new index is next to the old one: the
# site's database is on the same disk.
SPARE_BYTES = 1024**3
_CHUNK = 1024 * 1024


class NotFetched(Exception):
    """Why the index stays as it is."""


def _stamp(path: str) -> str:
    return path + ".sha256"


def current(path: str) -> str:
    """The SHA-256 the index here was published with, "" without one."""
    try:
        with open(_stamp(path), encoding="ascii") as f:
            return f.read().strip() if os.path.isfile(path) else ""
    except (OSError, ValueError):
        return ""


def published(source: str | None = None, opener=None) -> dict:
    """What is published: the small file, checked."""
    source, opener = source or SOURCE, opener or urllib.request.urlopen
    if not source.startswith("https://"):
        raise NotFetched(f"{source} is not an https address")
    url = f"{source}/{NAME}.json"
    try:
        with opener(url, timeout=TIMEOUT_S) as response:
            data = response.read(MAX_DESCRIPTION_BYTES + 1)
        found = json.loads(data[:MAX_DESCRIPTION_BYTES])
    except (OSError, ValueError) as error:
        raise NotFetched(f"{url}: {error}") from error
    sha256 = found.get("sha256") if isinstance(found, dict) else None
    if not (isinstance(sha256, str) and len(sha256) == 64 and all(c in "0123456789abcdef" for c in sha256)):
        raise NotFetched(f"{url} doesn't describe an index")
    if found.get("schema") != places.SCHEMA_VERSION:
        raise NotFetched(f"{url} describes an index of another layout ({found.get('schema')!r})")
    for key, most in (("bytes", MAX_PACKED_BYTES), ("index_bytes", MAX_INDEX_BYTES), ("places", None)):
        value = found.get(key)
        if not (isinstance(value, int) and not isinstance(value, bool) and value > 0 and (most is None or value <= most)):
            raise NotFetched(f"{url}: {key!r} is {value!r}")
    return found


def _check(path: str, described: dict) -> None:
    """The file is an index this code reads, the one described."""
    conn = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)
    try:
        schema = conn.execute("SELECT value FROM info WHERE key = 'schema'").fetchone()
        held = conn.execute("SELECT count(*) FROM place").fetchone()[0]
        conn.execute("SELECT rowid FROM place_words WHERE place_words MATCH 'a*' LIMIT 1").fetchall()
    finally:
        conn.close()
    if schema is None or schema[0] != str(places.SCHEMA_VERSION):
        raise NotFetched("the file is not an index of this layout")
    if held != described["places"]:
        raise NotFetched(f"the index holds {held} places, {described['places']} were announced")


def fetch(path: str | None = None, source: str | None = None, opener=None) -> dict:
    """The published index at `path` (the app's, by default). Returns what is
    published, and under "fetched" whether it was downloaded: not when it is
    the one already here. Raises NotFetched, the index here untouched."""
    try:
        from compression import zstd  # Python 3.14, the app's
    except ImportError as error:
        raise NotFetched(f"this Python can't unpack the index ({error})") from error

    path = path or places.db_path()
    source, opener = source or SOURCE, opener or urllib.request.urlopen
    described = published(source, opener)
    if current(path) == described["sha256"]:
        return {**described, "fetched": False}

    folder = os.path.dirname(os.path.abspath(path))
    try:
        free = shutil.disk_usage(folder).free
    except OSError as error:
        raise NotFetched(f"{folder}: {error}") from error
    if free < described["index_bytes"] + SPARE_BYTES:
        raise NotFetched(f"{free // 1024**2} MB free in {folder}: not enough for an index of {described['index_bytes'] // 1024**2} MB")

    url, part = f"{source}/{NAME}.db.zst", path + ".part"
    digest, unpack = hashlib.sha256(), zstd.ZstdDecompressor()
    read = written = 0
    deadline = time.monotonic() + DEADLINE_S
    try:
        with opener(url, timeout=TIMEOUT_S) as response, open(part, "wb") as out:
            # read1: what has arrived, so that a server sending a few bytes
            # at a time meets the deadline too.
            while chunk := response.read1(_CHUNK):
                read += len(chunk)
                if read > described["bytes"]:
                    raise NotFetched(f"{url} is larger than announced")
                if time.monotonic() > deadline:
                    raise NotFetched(f"{url} took more than {DEADLINE_S} s")
                digest.update(chunk)
                # Unpacked a piece at a time: what a chunk unpacks to isn't
                # known before the whole file has been checked.
                data = unpack.decompress(chunk, _CHUNK)
                while True:
                    written += len(data)
                    if written > described["index_bytes"]:
                        raise NotFetched(f"{url} unpacks to more than announced")
                    out.write(data)
                    if unpack.eof or unpack.needs_input:
                        break
                    data = unpack.decompress(b"", _CHUNK)
        if read != described["bytes"] or digest.hexdigest() != described["sha256"] or not unpack.eof:
            raise NotFetched(f"{url} is not the file announced")
        if written != described["index_bytes"]:
            raise NotFetched(f"{url} unpacks to {written} bytes, {described['index_bytes']} were announced")
        _check(part, described)
        os.replace(part, path)
        with open(_stamp(path) + ".part", "w", encoding="ascii") as f:
            f.write(described["sha256"] + "\n")
        os.replace(_stamp(path) + ".part", _stamp(path))
    except (OSError, EOFError, zstd.ZstdError, sqlite3.Error) as error:
        raise NotFetched(f"{url}: {error}") from error
    finally:
        for left in (part, _stamp(path) + ".part"):
            try:
                os.remove(left)
            except OSError:
                pass
    return {**described, "fetched": True}


def main(argv: list[str]) -> int:
    try:
        found = fetch(argv[0] if argv else None)
    except NotFetched as error:
        print(f"Place index not fetched: {error}", file=sys.stderr)
        return 1
    what = "fetched" if found["fetched"] else "already the one published"
    print(f"Place index {what}: {found['places']} places, data of {str(found.get('data_timestamp') or '?')[:10]}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
