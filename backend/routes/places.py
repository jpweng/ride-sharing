"""
GET /api/places?q=...            the named places a visitor is typing the name of
GET /api/places/at?lat=&lon=     the named places and addresses around a point

Hotels, shops, stations and venues by their name, and what is at a point
clicked on the map, from the site's own index of OpenStreetMap's places
(places.py, docs/place-search.md). Both answer in the shape of Photon's API,
which the pages asked before: a GeoJSON FeatureCollection.

Public, like the search of drives: the address fields are there before
anybody signs in. They only read the index.

503 "places_unavailable" where there is no index (a developer's machine, a
server before its first one arrived): the pages then show no named places,
as when the service they asked before didn't answer.
"""
import logging
import sqlite3
from typing import Annotated

from fastapi import APIRouter, Query

import places
from api import api_error

router = APIRouter()
logger = logging.getLogger("uvicorn.error")

Lat = Annotated[float, Query(ge=-90, le=90)]
Lon = Annotated[float, Query(ge=-180, le=180)]
# The page's language, for the country's name.
Lang = Annotated[str, Query(pattern=r"^[a-z]{0,2}$")]


def _answer(ask):
    if not places.available():
        raise api_error(503, "places_unavailable", "Place search is not available at the moment")
    try:
        return ask()
    except (sqlite3.Error, OSError):
        # A file that isn't an index, or one taken away meanwhile.
        logger.exception("The place index can't be read")
        raise api_error(503, "places_unavailable", "Place search is not available at the moment")


@router.get("/api/places")
def find_places(
    q: Annotated[str, Query(max_length=200)],
    lat: Lat | None = None,
    lon: Lon | None = None,
    limit: Annotated[int, Query(ge=1, le=20)] = 12,
    lang: Lang = "",
):
    """The places whose name starts as typed, the best match first; the
    point is where the map is looking, for the nearer of two equals."""
    return _answer(lambda: places.search(q, lat, lon, limit, lang))


@router.get("/api/places/at")
def places_at(
    lat: Lat,
    lon: Lon,
    radius: Annotated[float, Query(gt=0, le=places.MAX_RADIUS_M)] = 100.0,
    lang: Lang = "",
):
    """What is within `radius` metres of the point, nearest first."""
    return _answer(lambda: places.at(lat, lon, radius, lang))
