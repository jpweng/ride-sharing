# Outside services: knowing when one fails

The site depends on services it doesn't run: public transport connections, ticket prices, address
search, the map, sign-in with Google or Apple, email, photo storage. When one of them fails, the
site carries on without it (no public transport options, the distance tariff, no suggestions under
an address field), so nothing breaks loudly. `backend/upstream.py` writes each failure to the log
instead, one line per failure:

```
upstream_failure service=transport_opendata source=traffic status=503
upstream_failure service=photon source=check error=timeout
upstream_failure service=ses source=traffic status=400 error=AccountSuspendedException more=4
```

- `service`: which one, by the names in the tables below.
- `source`: `traffic` for a call the site made for a user, `check` for one of the periodic checks.
- `status`: the HTTP status the service answered, or
- `error`: what went wrong in a word: `timeout`, `connection` (it can't be reached), `unreadable`
  (an answer that isn't the JSON or XML it should be), `unexpected` (a check's question answered
  with nothing), or the error's name.
- `more`: a service that keeps failing gets one line a minute at most; this is how many failures
  were left out since the line before.

In production the log goes to CloudWatch Logs (the `app` stream of the log group, see
[Deploying to AWS](deploying-to-aws.md)). Nothing sends an alert on these lines yet.

## What counts as a failure

- The service can't be reached, or doesn't answer in time.
- It answers with one of its own errors (HTTP 500 and above), with "too many requests" (429), or
  refuses the key (401, 403).
- Its answer can't be read.

Another 4xx status is an answer about that one request (a place that doesn't exist, a sign-in code
used twice, a trip the price service has no price for) and is not recorded. A check is stricter:
its question is always a good one, so any error counts.

## The site's own calls

Recorded where the call is made, then handled as before: the search still answers, the sign-in
still says it failed.

| `service` | What | Where |
|---|---|---|
| `transport_opendata` | transport.opendata.ch: stops and connections | `transit.ask()` |
| `ojp` | opentransportdata.swiss: ticket prices | `fares._post_xml()` |
| `google_sign_in`, `apple_sign_in` | the provider's token service and signing keys | `social.py` |
| `ses` | Amazon SES: every email. Also its errors that stop all sending: a suspended or paused account, the daily quota, an unverified sender domain. Not an address it refuses | `mailer.SesBackend` |
| `s3` | Amazon S3: profile photos. Not a photo that doesn't exist | `photos.S3Storage` |

A new call to an outside service goes inside `with upstream.watched(<service>):`, with its
`raise_for_status()` and the reading of its answer; code that reads the status itself calls
`upstream.answered()`, and a boto3 call `upstream.aws_failed()`.

## The checks

The site's traffic alone says nothing for hours, and the server never sees what the visitors'
browsers ask (address search, the map). So every five minutes (`CHECK_INTERVAL_S`) a background
task asks each service a small, fixed question, one after the other, with a 10-second limit each.
Nothing of a visitor's is in these questions.

| `service` | Question | Checked |
|---|---|---|
| `transport_opendata` | the stations named "Bern", and one connection from Bern to Zürich HB | always |
| `ojp` | the price of Lausanne to Genève: two requests, **once an hour** (the service is free of charge up to a number of requests a day, see [Train fares](train-fares.md)) | with `OJP_API_KEY` |
| `geoadmin` | geo.admin.ch's address search for "Bern" | always |
| `photon` | Photon's place search for "Bern" | always |
| `nominatim` | Nominatim's status page | always |
| `osm_tiles` | OpenStreetMap's map image of the whole world | always |
| `unpkg` | the map library's file, without downloading it | always |
| `google_sign_in`, `apple_sign_in` | the provider's signing keys | while the provider is offered |
| `osrm` | a short route in Bern, from our own routing server ([Routing](routing.md)) | always |

The checks for the browser's services ask from the server, so they tell that a service is down,
not that one visitor can't reach it. Amazon SES and S3 have no check: sending an email or storing
a photo every five minutes would be the only way to ask.

**Switch:** `UPSTREAM_CHECKS=on` runs the checks; missing or anything else, they don't run, so
tests and a developer's machine ask nothing. Production sets it to `on` (`deploy/compose.yaml`);
the optional repo variable `UPSTREAM_CHECKS=off` stops them at the next deploy. The site's own
calls are recorded either way.

## Not watched

- Stripe (payments are switched off; see [Payments](payments.md)).
- The transport operators' logos, and the links that open Google Maps or sbb.ch in the browser.
- Let's Encrypt: Caddy renews the certificates and logs what fails, in the `proxy` stream.
