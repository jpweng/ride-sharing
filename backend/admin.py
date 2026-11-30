"""
Admin tasks without an admin UI. Run on the server (Session Manager shell):

    docker compose exec app python backend/admin.py ban someone@example.ch
    docker compose exec app python backend/admin.py unban someone@example.ch
    docker compose exec app python backend/admin.py reports
    docker compose exec app python backend/admin.py close-report 12 "warned by email"
    docker compose exec app python backend/admin.py payments
    docker compose exec app python backend/admin.py refund-payment 7
    docker compose exec app python backend/admin.py release-payment 7
    docker compose exec app python backend/admin.py check-fares

A banned account's sessions end at once; it can't sign in again (no link is
sent, and an earlier link is refused) until it's unbanned. Its drives and
requests stay until they expire; cancel or delete them separately if needed.

`reports` lists the reports users filed that are still open (reports.py),
the oldest first; `close-report` marks one handled, with an optional note.

`payments` lists the payments on hold because their passenger said the
ride didn't take place (payments.py; each also filed a report).
`refund-payment` gives one back to the passenger in full;
`release-payment` lets it go to the driver, at the next hourly run. Both
sides are told the outcome.

`check-fares` asks the ticket price service (fares.py, OJP_API_KEY) for
four trips and prints what it answers next to the distance tariff: to see
that the key works and the prices make sense, before or after it is set in
production (docs/train-fares.md). It needs no database, so it also runs on a
developer's machine: `OJP_API_KEY=... uv run python backend/admin.py check-fares`.
Eight requests, of the service's 20,000 a day.
"""
import argparse
import sys
import xml.etree.ElementTree as ET
import requests

import auth
import database as db
import fares
import matching
import payments
import reports


# Trips to check the price service with: along the lake, between two
# cities, and two the distance tariff says nothing about (a mountain
# railway; a train and a bus over a pass).
FARE_CHECKS = [
    ({"id": "8501120", "name": "Lausanne", "lat": 46.5168, "lon": 6.6291}, {"id": "8501008", "name": "Genève", "lat": 46.2102, "lon": 6.1424}),
    ({"id": "8503000", "name": "Zürich HB", "lat": 47.3779, "lon": 8.5403}, {"id": "8507000", "name": "Bern", "lat": 46.9490, "lon": 7.4391}),
    ({"id": "8501605", "name": "Visp", "lat": 46.2940, "lon": 7.8815}, {"id": "8501689", "name": "Zermatt", "lat": 46.0243, "lon": 7.7481}),
    ({"id": "8509268", "name": "Scuol-Tarasp", "lat": 46.7947, "lon": 10.2837},
     {"id": "8581567", "name": "Müstair, Clostra Son Jon", "lat": 46.6296, "lon": 10.4487}),
]


def _tickets(delivery: ET.Element) -> list[str]:
    """The tickets of a fare answer, each kind once with how many of the
    trips it was the answer for, as lines to read."""
    def text(product, *tags):
        return next((found.strip() for tag in tags if (found := product.findtext(f"{{{fares.OJP_NS}}}{tag}"))), "-")
    seen: dict[str, int] = {}
    for p in delivery.iter(f"{{{fares.OJP_NS}}}FareProduct"):
        line = (f"{text(p, 'FareProductId')} {text(p, 'FareProductName')}: {text(p, 'Currency')} {text(p, 'Price')},"
                f" {text(p, 'FareClass', 'TravelClass')}, card {text(p, 'RequiredCard')}")
        seen[line] = seen.get(line, 0) + 1
    return [f"{line} (x{count})" for line, count in sorted(seen.items())]


def check_fares(out=print) -> int:
    """Asks the price service for FARE_CHECKS' trips, as the site does
    (fares.ask_ojp_full_fare), and says what it answered. 0 when every trip
    got a price."""
    if not fares._api_key():
        out("OJP_API_KEY isn't set: the site shows the distance tariff, and no price on mountain lines.")
        return 1
    out(f"Departures asked for: {fares.OJP_TRIPS_ASKED} from {fares.price_check_time()} (Swiss time).")
    priced = 0
    for a, b in FARE_CHECKS:
        tariff = fares.fare_for_straight_km(matching.haversine_km(a["lat"], a["lon"], b["lat"], b["lon"]))
        out(f"{a['name']} -> {b['name']} (the tariff on the straight line: CHF {tariff['full_chf']:.2f})")
        try:
            trips = fares.ojp_trips(a, b)
            if not trips:
                out("  no trip in the answer to the trip request")
                continue
            delivery = fares.ojp_fare_delivery(trips)
        except requests.HTTPError as err:
            out(f"  refused: HTTP {err.response.status_code} from {err.response.url}: {err.response.text[:300]!r}")
            if err.response.status_code in (401, 403):
                out("  The key isn't accepted there: the other trips aren't asked for.")
                break
            continue
        except (requests.RequestException, ET.ParseError) as err:
            out(f"  failed: {err}")
            continue
        if delivery is None:
            out(f"  {len(trips)} trips, and no price for any of them")
            continue
        full = fares.parse_ojp_full_fare(delivery)
        priced += full is not None
        out(f"  full fare: CHF {full:.2f}, half fare CHF {fares.half_fare_chf(full):.2f}" if full is not None
            else "  no price the site would show, among:")
        for line in _tickets(delivery):
            out(f"    {line}")
    out(f"{priced} of {len(FARE_CHECKS)} trips priced.")
    return 0 if priced == len(FARE_CHECKS) else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=[
        "ban", "unban", "reports", "close-report", "payments", "refund-payment", "release-payment", "check-fares",
    ])
    parser.add_argument("target", nargs="?", help="ban, unban: the account's email; close-report: the report's"
                                                  " number; refund-payment, release-payment: the payment's number")
    parser.add_argument("note", nargs="?", help="close-report: what was done")
    args = parser.parse_args(argv)

    if args.action == "check-fares":  # asks the price service, and touches no database
        return check_fares()
    db.init_db()
    if args.action == "reports":
        found = reports.open_reports()
        print("\n\n".join(reports.as_text(r) for r in found) if found else "No open reports.")
        return 0
    if args.action == "payments":
        held = payments.on_hold()
        print("\n\n".join(payments.as_text(p) for p in held) if held else "No payments on hold.")
        return 0
    if args.action in ("refund-payment", "release-payment"):
        refund = args.action == "refund-payment"
        if not (args.target or "").isdigit() or not payments.resolve_dispute(int(args.target), refund=refund):
            print(f"No payment {args.target} on hold", file=sys.stderr)
            return 1
        print(f"{'refunded' if refund else 'released'}: payment {args.target}")
        return 0
    if not args.target:
        parser.error(f"{args.action} needs {'a report number' if args.action == 'close-report' else 'an email address'}")
    if args.action == "close-report":
        if not args.target.isdigit() or not reports.close(int(args.target), args.note):
            print(f"No open report {args.target}", file=sys.stderr)
            return 1
        print(f"closed: report {args.target}")
        return 0
    email = auth.normalize_email(args.target)
    if not db.set_banned(email, args.action == "ban"):
        print(f"No account with the email {email}", file=sys.stderr)
        return 1
    print(f"{args.action}ned: {email}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
