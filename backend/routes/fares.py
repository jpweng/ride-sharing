"""
GET /api/fares/{key} -- the price of a public transport connection that a
search gave as still being asked for ("fare_pending": the key,
fares.priced). The page shows that the price is loading and asks here,
instead of showing a figure that would be another at the next search
(docs/train-fares.md, "A price that is still loading").

Answers {"known": true, "fare": ..., "pending": ...} once the price is
known, or after FARE_ANSWER_WAIT_S: "pending" then says the service still
hasn't answered, and the page may ask once more. "fare" is what a search
gives: the service's price, the distance tariff, the sum of the connection's
parts, or null. {"known": false, "fare": null, "pending": false} for a key
the server doesn't know (any more: it keeps them a quarter of an hour, and
forgets them when it restarts): the page keeps what the search gave.

Public, like the search. Only a search gives keys, so nothing can be asked
of the price service here that a search didn't already ask.
"""
from typing import Annotated

from fastapi import APIRouter, Path

import fares

router = APIRouter()

# How long an answer waits for the service: a price takes about 1.5 s, one
# in parts about twice that.
FARE_ANSWER_WAIT_S = 6.0


@router.get("/api/fares/{key}")
def pending_fare(key: Annotated[str, Path(pattern=r"^[0-9a-f]{20}$")]):
    found = fares.pending_fare(key, FARE_ANSWER_WAIT_S)
    if found is None:
        return {"known": False, "fare": None, "pending": False}
    fare, pending = found
    return {"known": True, "fare": fare, "pending": pending}
