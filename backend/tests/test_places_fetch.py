"""
The published index of named places brought to a machine (places_fetch.py,
docs/place-search.md, "How the index reaches the server"): downloaded only
when it is another one, checked before it takes the place of the one here,
and the one here untouched whenever anything is wrong.
"""
import hashlib
import io
import json
import os
import shutil
import subprocess
import urllib.error
from compression import zstd
from pathlib import Path

import pytest

import places
import places_fetch
from test_places import LINES, place

SOURCE = "https://example.org/places"
PACK = Path(__file__).resolve().parents[2] / "places" / "pack-index.sh"


class Published:
    """A folder of published files, in place of the network. Counts what
    was asked for."""

    def __init__(self, tmp_path, lines=LINES):
        built = tmp_path / "published.db"
        counts = places.build(lines, str(built))
        index = built.read_bytes()
        packed = zstd.compress(index)
        self.description = {
            "schema": places.SCHEMA_VERSION, "sha256": hashlib.sha256(packed).hexdigest(), "bytes": len(packed),
            "index_bytes": len(index), "places": counts["places"], "data_timestamp": counts["data_timestamp"],
        }
        self.files = {f"{places_fetch.NAME}.db.zst": packed}
        self.asked = []

    def __call__(self, url, timeout=None):
        assert url.startswith(SOURCE + "/") and timeout == places_fetch.TIMEOUT_S
        name = url[len(SOURCE) + 1:]
        self.asked.append(name)
        files = {f"{places_fetch.NAME}.json": json.dumps(self.description).encode(), **self.files}
        if name not in files:
            raise urllib.error.HTTPError(url, 404, "Not Found", None, None)
        return io.BytesIO(files[name])


@pytest.fixture
def published(tmp_path):
    return Published(tmp_path)


@pytest.fixture
def here(tmp_path, monkeypatch):
    """Where the index goes on this machine, with room on its disk."""
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(places_fetch, "SPARE_BYTES", 0)
    return str(tmp_path / "data" / "places.db")


def _reads(path, monkeypatch, text="kunsthaus zur"):
    monkeypatch.setenv(places.DB_ENV, path)
    try:
        return [f["properties"]["name"] for f in places.search(text)["features"]]
    finally:
        places.forget()


def test_the_published_index_is_fetched_and_read(published, here, monkeypatch):
    found = places_fetch.fetch(here, SOURCE, published)
    assert found == {**published.description, "fetched": True}
    assert _reads(here, monkeypatch) == ["Kunsthaus"]
    assert places_fetch.current(here) == published.description["sha256"]
    assert sorted(os.listdir(os.path.dirname(here))) == ["places.db", "places.db.sha256"]


def test_the_one_already_here_is_not_downloaded_again(published, here):
    places_fetch.fetch(here, SOURCE, published)
    published.asked.clear()
    assert places_fetch.fetch(here, SOURCE, published)["fetched"] is False
    assert published.asked == [f"{places_fetch.NAME}.json"]


def test_a_newer_one_takes_its_place(published, here, tmp_path, monkeypatch):
    places_fetch.fetch(here, SOURCE, published)
    assert _reads(here, monkeypatch, "seehotel") == []
    (tmp_path / "newer").mkdir()
    newer = Published(tmp_path / "newer", [*LINES, place("Seehotel", "tourism", "hotel", 9.69, 47.50, city="Bregenz", country="at")])
    assert places_fetch.fetch(here, SOURCE, newer)["fetched"] is True
    assert _reads(here, monkeypatch, "seehotel") == ["Seehotel"]
    assert places_fetch.current(here) == newer.description["sha256"]


def test_an_index_without_its_stamp_is_fetched_again(published, here):
    places_fetch.fetch(here, SOURCE, published)
    os.remove(here + ".sha256")
    assert places_fetch.current(here) == ""
    assert places_fetch.fetch(here, SOURCE, published)["fetched"] is True


def _stays_as_it_was(here, source, opener, reason):
    """The fetch gives up for `reason`, and the index here is the one before."""
    before = open(here, "rb").read() if os.path.exists(here) else None
    stamp = places_fetch.current(here)
    with pytest.raises(places_fetch.NotFetched, match=reason):
        places_fetch.fetch(here, source, opener)
    assert (open(here, "rb").read() if os.path.exists(here) else None) == before
    assert places_fetch.current(here) == stamp
    assert [name for name in os.listdir(os.path.dirname(here)) if name.endswith(".part")] == []


def test_nothing_published_yet(published, here):
    def nothing(url, timeout=None):
        raise urllib.error.HTTPError(url, 404, "Not Found", None, None)

    _stays_as_it_was(here, SOURCE, nothing, "404")
    assert not os.path.exists(here)


def test_a_server_that_does_not_answer(published, here):
    places_fetch.fetch(here, SOURCE, published)

    def silent(url, timeout=None):
        raise TimeoutError("timed out")

    _stays_as_it_was(here, SOURCE, silent, "timed out")


def test_only_https(published, here):
    _stays_as_it_was(here, "http://example.org/places", published, "not an https address")
    _stays_as_it_was(here, "file:///tmp", published, "not an https address")
    assert published.asked == []


@pytest.mark.parametrize("description, reason", [
    ({"sha256": "abc"}, "doesn't describe an index"),
    ({"sha256": 5}, "doesn't describe an index"),
    ({"schema": places.SCHEMA_VERSION + 1}, "another layout"),
    ({"bytes": 0}, "'bytes' is 0"),
    ({"bytes": "12"}, "'bytes' is '12'"),
    ({"bytes": places_fetch.MAX_PACKED_BYTES + 1}, "'bytes'"),
    ({"index_bytes": places_fetch.MAX_INDEX_BYTES + 1}, "'index_bytes'"),
    ({"places": True}, "'places' is True"),
])
def test_a_description_that_is_not_one(published, here, description, reason):
    published.description.update(description)
    _stays_as_it_was(here, SOURCE, published, reason)
    assert published.asked == [f"{places_fetch.NAME}.json"]


def test_a_description_that_is_not_json(published, here):
    def page(url, timeout=None):
        return io.BytesIO(b"<html>Not here</html>")

    _stays_as_it_was(here, SOURCE, page, "places-v1.json")
    published.description = ["a", "list"]
    _stays_as_it_was(here, SOURCE, published, "doesn't describe an index")


def test_another_file_than_the_one_announced(published, here):
    places_fetch.fetch(here, SOURCE, published)
    # A newer description, the file still the one before (or tampered with).
    published.description["sha256"] = "0" * 64
    _stays_as_it_was(here, SOURCE, published, "not the file announced")


def test_a_file_larger_than_announced(published, here):
    published.description["bytes"] -= 1
    _stays_as_it_was(here, SOURCE, published, "larger than announced")


def test_a_file_cut_short(published, here):
    name = f"{places_fetch.NAME}.db.zst"
    published.files[name] = published.files[name][:-100]
    _stays_as_it_was(here, SOURCE, published, "not the file announced")


def test_a_file_that_unpacks_to_more_than_announced(published, here, monkeypatch):
    # Announced small, the file a few KB that unpack to 50 MB: stopped at
    # the size announced, a piece at a time.
    bomb = zstd.compress(b"\0" * (50 * 1024 * 1024))
    published.files[f"{places_fetch.NAME}.db.zst"] = bomb
    published.description.update(sha256=hashlib.sha256(bomb).hexdigest(), bytes=len(bomb), index_bytes=4096)
    sizes, remove = [], os.remove
    monkeypatch.setattr(os, "remove", lambda path: (sizes.append(os.path.getsize(path)) if os.path.exists(path) else None, remove(path))[1])
    _stays_as_it_was(here, SOURCE, published, "unpacks to more than announced")
    assert sizes == [0]  # given up at the first piece, before writing it


def test_a_file_that_is_not_packed(published, here):
    garbage = b"not zstd at all" * 1000
    published.files[f"{places_fetch.NAME}.db.zst"] = garbage
    published.description.update(sha256=hashlib.sha256(garbage).hexdigest(), bytes=len(garbage))
    _stays_as_it_was(here, SOURCE, published, "places-v1.db.zst")


@pytest.mark.parametrize("content, reason", [
    (b"not a database, whatever was announced" * 100, "places-v1.db.zst"),
    (None, "holds 16 places, 99 were announced"),
])
def test_a_file_that_is_not_the_index_described(published, here, content, reason):
    if content is None:
        published.description["places"] = 99
    else:
        packed = zstd.compress(content)
        published.files[f"{places_fetch.NAME}.db.zst"] = packed
        published.description.update(sha256=hashlib.sha256(packed).hexdigest(), bytes=len(packed), index_bytes=len(content))
    _stays_as_it_was(here, SOURCE, published, reason)


def test_too_little_room_on_the_disk(published, here, monkeypatch):
    places_fetch.fetch(here, SOURCE, published)
    published.description["sha256"] = "1" * 64
    published.asked.clear()
    monkeypatch.setattr(places_fetch, "SPARE_BYTES", 1024**3)
    monkeypatch.setattr(shutil, "disk_usage", lambda folder: shutil._ntuple_diskusage(4 * 1024**3, 3 * 1024**3 + 512 * 1024**2, 512 * 1024**2))
    _stays_as_it_was(here, SOURCE, published, "512 MB free")
    assert published.asked == [f"{places_fetch.NAME}.json"]  # nothing downloaded


def test_a_download_that_takes_too_long(published, here, monkeypatch):
    monkeypatch.setattr(places_fetch, "DEADLINE_S", -1)
    _stays_as_it_was(here, SOURCE, published, "took more than")


def test_the_command_says_what_it_did(published, here, monkeypatch, capsys):
    monkeypatch.setattr(places_fetch.urllib.request, "urlopen", published)
    monkeypatch.setattr(places_fetch, "SOURCE", SOURCE)
    assert places_fetch.main([here]) == 0
    assert capsys.readouterr().out == "Place index fetched: 16 places, data of 2026-12-06\n"
    assert places_fetch.main([here]) == 0
    assert capsys.readouterr().out == "Place index already the one published: 16 places, data of 2026-12-06\n"
    published.description["schema"] = 2
    assert places_fetch.main([here]) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err.startswith("Place index not fetched: ") and "another layout" in captured.err


def test_the_command_fetches_to_where_the_app_reads(published, here, monkeypatch, capsys):
    monkeypatch.setattr(places_fetch.urllib.request, "urlopen", published)
    monkeypatch.setattr(places_fetch, "SOURCE", SOURCE)
    monkeypatch.setenv(places.DB_ENV, here)
    assert places_fetch.main([]) == 0 and os.path.isfile(here)


# ---------------------------------------------------------------------
# On the server, and what the workflow publishes
# ---------------------------------------------------------------------
def test_a_deploy_fetches_it_before_the_app_starts_and_goes_on_without():
    root = PACK.parents[1]
    script = (root / "deploy" / "deploy.sh").read_text()
    fetch = script.index("docker compose run --rm --no-deps -T app python backend/places_fetch.py")
    assert script.index("docker compose pull") < fetch < script.index("docker compose up")
    assert script[fetch:].split("\n")[1].lstrip().startswith("|| echo")  # a failure is said, not fatal
    # Where it is fetched to is where the app reads it: the data volume.
    assert "PLACES_DB: /data/places.db" in (root / "deploy" / "compose.yaml").read_text()


@pytest.mark.skipif(shutil.which("zstd") is None, reason="needs the zstd command, as the workflow's machine has")
def test_what_the_workflow_packs_is_what_is_fetched(tmp_path, here):
    index, folder = tmp_path / "built.db", tmp_path / "packed"
    places.build(LINES, str(index))
    said = subprocess.run([str(PACK), str(index), str(folder)], capture_output=True, text=True, check=True).stdout
    assert sorted(os.listdir(folder)) == ["places-v1.db.zst", "places-v1.json"]
    assert said.startswith("Packed: ") and "places-v1.db.zst" in said
    described = json.loads((folder / "places-v1.json").read_text())
    assert described["schema"] == places.SCHEMA_VERSION and described["places"] == 16
    assert described["index_bytes"] == index.stat().st_size and described["data_timestamp"].startswith("2026-12-06")

    def opener(url, timeout=None):
        return open(folder / url.rsplit("/", 1)[1], "rb")

    assert places_fetch.fetch(here, SOURCE, opener) == {**described, "fetched": True}
    assert Path(here).read_bytes() == index.read_bytes()
