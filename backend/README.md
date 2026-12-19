# BreatheWise backend

A small [FastAPI](https://fastapi.tiangolo.com/) service that will feed the BreatheWise frontend with **official CPCB station readings** from [data.gov.in](https://data.gov.in/resource/real-time-air-quality-index-various-locations).

> **Status: early skeleton.** It works end to end against a mocked data.gov.in (117 automated tests). The **field names** it parses now match what you saw when testing the live CPCB API, but this backend has **not itself been run end to end against the live API**. Please read [What is verified and what is not](#what-is-verified-and-what-is-not).

## What it does today

| Endpoint | Purpose |
|---|---|
| `GET /health` | Is the server up? Also says whether an API key is configured (true/false only). |
| `GET /air/current?latitude=..&longitude=..` | Pollutant readings from the **nearest CPCB station with usable data**. |
| `GET /grounds/nearby?latitude=..&longitude=..` | Nearby OSM sports facilities and their available tags. |

Optional query parameter for `/air/current`: `max_distance_km` (default `25`, maximum `100`).

Optional query parameters for `/grounds/nearby`: `radius_km` (default `8`,
maximum `25`) and `sport`. `soccer` is normalized to `football`; semicolon-
separated sport values are split. Original OSM tag values remain separate and
unchanged. A facility type never causes a sport to be inferred.

`/grounds/nearby` uses live Overpass data first. On recognized transient
Overpass failures (timeout, rate limit, unavailable or upstream error), it
uses the configured curated JSON dataset when one is available. A successful
empty Overpass response is authoritative and does **not** trigger fallback.
The response `source.kind` identifies whether records came from live OSM or
the curated dataset.

Interactive docs are generated automatically at <http://127.0.0.1:8000/docs>.

## Ground rules this code follows

- **CPCB remains primary.** Fresh usable CPCB station data is returned as `source.kind: "station_measurement"`. Open-Meteo is used only when CPCB is unavailable or has no usable current station reading.
- **Model estimates are explicit.** Open-Meteo fallback responses use `status: "model_estimate"` and `source.kind: "model_estimate"`. Their `estimate.valid_at` is not presented as a station observation.
- **CPCB NAQI and Open-Meteo US AQI stay separate.** CPCB responses never calculate NAQI. Open-Meteo responses pass through only the provider's US AQI and label it as US AQI, never CPCB NAQI.
- **Missing means `null`, never `0`.** `NA`, blanks, text and negative numbers become `null`, with a `note` explaining why.
- **Coverage is never overstated.** Every response includes a `coverage` block (records fetched, whether the download may be incomplete, stations with coordinates). Complete Pan-India coverage has **not** been verified.
- **The API key is never hardcoded, logged or returned.** See [Security](#security).

### Open-Meteo fallback terms and attribution

- The free Open-Meteo API is documented for **non-commercial use only**. The official terms list limits of 10,000 calls/day, 5,000 calls/hour and 600 calls/minute.
- This repository does **not** claim permission for commercial use. Commercial use requires an Open-Meteo paid API subscription.
- Open-Meteo API data is offered under CC BY 4.0. The API response includes attribution text for Open-Meteo and the CAMS data provider; the application must preserve that attribution.
- Official references: [Open-Meteo Terms](https://open-meteo.com/en/terms), [Open-Meteo Licence](https://open-meteo.com/en/licence), and [Air Quality API documentation](https://open-meteo.com/en/docs/air-quality-api).

## Project layout

```
backend/
├── app/
│   ├── main.py                  # creates the FastAPI app, CORS, error handler
│   ├── config.py                # Settings; reads DATA_GOV_IN_API_KEY etc.
│   ├── dependencies.py          # shared Settings + client objects
│   ├── errors.py                # safe, typed errors -> HTTP status codes
│   ├── schemas.py               # shape of every JSON response
│   ├── routers/
│   │   ├── health.py            # GET /health
│   │   ├── air.py               # GET /air/current
│   │   └── grounds.py           # GET /grounds/nearby
│   └── services/
│       ├── cpcb_client.py       # talks to data.gov.in (paging, retries, timeouts, cache)
│       ├── cpcb_parser.py       # raw rows -> stations/pollutants, handles NA
│       ├── air_service.py       # nearest station, staleness, honest status
│       ├── overpass_client.py   # Overpass HTTP, query and bounded cache
│       ├── ground_service.py    # OSM parsing, normalization and distance
│       └── geo.py               # distance calculation
├── tests/                       # pytest suite; mocked upstream, synthetic data
├── requirements.txt             # runtime dependencies
├── requirements-dev.txt         # + pytest
├── pytest.ini
├── .env.example                 # copy to .env and add your key
└── .gitignore                   # keeps .env out of git
```

How a request flows: `routers/air.py` → `services/air_service.py` → `cpcb_client.py` (download) → `cpcb_parser.py` (clean up) → back in `air_service.py` (pick the nearest usable station, flag stale data) → JSON.

## Local setup

You need **Python 3.10 or newer** and your own data.gov.in API key (sign in at data.gov.in, then Dashboard → MyAccount).

Run these from the `backend/` folder.

**macOS / Linux**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env
```

**Windows (PowerShell)**
```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
copy .env.example .env
```

Then open `.env` in an editor and put your key after `DATA_GOV_IN_API_KEY=`. Do not put quotes or spaces around it, and never paste the key into chat, issues or commits.

Alternatively, skip `.env` and set the variable in your shell (`export DATA_GOV_IN_API_KEY=...` on macOS/Linux, `$env:DATA_GOV_IN_API_KEY="..."` in PowerShell).

> The key is read once when the server starts. **Restart the server after changing it.**

## Run the server

```bash
uvicorn app.main:app --reload --port 8000
```

Try it from another terminal:

```bash
# 1. Is it running?
curl http://127.0.0.1:8000/health

# 2. Nearest CPCB station to Kanpur's centre (the frontend's default city)
curl "http://127.0.0.1:8000/air/current?latitude=26.4499&longitude=80.3319"

# 3. Bhopal (station coverage here is unconfirmed - see below)
curl "http://127.0.0.1:8000/air/current?latitude=23.2599&longitude=77.4126"

# 4. A wider search radius
curl "http://127.0.0.1:8000/air/current?latitude=26.4499&longitude=80.3319&max_distance_km=50"

# 5. Nearby sports grounds
curl "http://127.0.0.1:8000/grounds/nearby?latitude=26.4499&longitude=80.3319&radius_km=8"

# 6. Nearby football grounds (soccer is normalized to football)
curl "http://127.0.0.1:8000/grounds/nearby?latitude=26.4499&longitude=80.3319&sport=football"
```

Without a key, `/health` still works and `/air/current` returns HTTP 503 with `api_key_not_configured`.

## Run the tests

```bash
pytest
```

The tests never touch the network, need no key, and never really wait (retry pauses are faked). They use an in-memory fake of data.gov.in with **synthetic** records ("Test Station A") that use the live field names by default, plus one fixture that copies the structure of a real record you supplied (Kareemganj, Gaya). The tests cover both the live field names and the older `pollutant_*` aliases, missing/`NA` values, no-unit rows, missing/`NA` values, stale and expired readings, paging, caching, every error path, and a check that the API key never appears in responses or logs.

You may see a deprecation warning about `httpx` and `starlette.testclient`; it comes from the test tooling and is harmless.

## Response shape

The block below only illustrates the **structure**. Every value is a placeholder, not real data. Fields marked `...` are shortened.

```jsonc
{
  "status": "ok",                  // ok | no_data | no_station_coordinates | no_station_in_range | no_recent_data
  "message": "Showing the nearest CPCB station with usable pollutant readings.",
  "query": { "latitude": 0.0, "longitude": 0.0, "max_distance_km": 25 },
  "source": {
    "provider": "CPCB real-time air quality feed via data.gov.in",
    "kind": "station_measurement",
    "retrieved_at": "<when this backend downloaded the data>",
    ...
  },
  "station": { "name": "<station>", "city": "<city>", "state": "<state>",
               "latitude": 0.0, "longitude": 0.0, "distance_km": 0.0 },
  "observed_at": "<newest reading time, +05:30>",
  "age_minutes": 0,
  "is_stale": false,
  "pollutants": {
    "pm2_5": { "label": "PM2.5", "available": true, "average": 0.0,
               "minimum": 0.0, "maximum": 0.0, "unit": null,
               "is_stale": false, "quality_flags": [], "note": null },
    "pm10":  { "label": "PM10", "available": false, "average": null,
               "note": "Not reported by this station." },
    ...                            // also carbon_monoxide, nitrogen_dioxide, sulphur_dioxide, ozone
  },
  "aqi": { "available": false, "value": null, "standard": "CPCB NAQI", "reason": "..." },
  "coverage": { "records_fetched": 0, "pages_fetched": 0, "possibly_truncated": false,
                "stations_in_feed": 0, "stations_with_coordinates": 0, "note": "..." },
  "warnings": [ "..." ]
}
```

The six core `pollutants` keys (`pm2_5`, `pm10`, `carbon_monoxide`, `nitrogen_dioxide`, `sulphur_dioxide`, `ozone`) match the keys the frontend already uses in `app.jsx`, so connecting it later is straightforward.

### Errors

All errors look like `{"error": {"code": "...", "message": "..."}}`.

| Situation | HTTP | `code` |
|---|---|---|
| No API key configured | 503 | `api_key_not_configured` |
| data.gov.in rejected the key (401/403) | 502 | `upstream_rejected_key` |
| data.gov.in rate limit (429) | 503 | `upstream_rate_limited` |
| data.gov.in timed out (after retries) | 504 | `upstream_timeout` |
| Network failure, HTTP 502/503/504 (after retries) or other HTTP error | 502 | `upstream_error` |
| The 60-second download budget ran out | 504 | `upstream_timeout` |
| Invalid JSON / unexpected format | 502 | `upstream_bad_response` |
| Bad query parameters | 422 | (FastAPI validation error) |

## Reliability: timeouts, retries and incomplete downloads

data.gov.in is sometimes slow, so the client is defensive, but it never trades data integrity for availability.

**Retries.** Each page gets up to **3 attempts** (the first try plus 2 retries), with a short pause that doubles each time (about 0.5 s, then 1 s).

| Failure | Retried? |
|---|---|
| Timeout, connection or transport error | Yes |
| HTTP 502, 503, 504 | Yes |
| HTTP 401 / 403 (bad key) | **No** |
| HTTP 429 (rate limited) | **No** |
| Any other 4xx, or HTTP 500 | **No** |
| Invalid JSON, or a response without a `records` list | **No** |

**Caps.** Across one whole download there are at most **6 retries** in total and a **60-second** time budget, so a flaky API cannot make a request run for minutes. Whichever limit is hit first ends the retrying.

**All or nothing.** If any page still fails after its retries, `/air/current` returns an error (502 or 504). It does **not** return the pages that did arrive, because the feed is not sorted by location and the missing page might hold the nearest station. A partial result could therefore show a farther station as if it were the nearest. Failed downloads are never cached either, so the next request tries again.

**Cache.** Only complete downloads (`possibly_truncated: false`) are reused for 15 minutes. A truncated download, such as one that hit the page cap, is returned with its warnings but not cached, so the next request downloads again. There is no stale-if-error: once the cache expires, a failed refresh is an error unless the Open-Meteo fallback is enabled.

**Coverage.** If the download stops at the page cap or has fewer rows than the dataset's reported total, the response says so (`coverage.possibly_truncated: true` plus a warning). The coverage note always says complete Pan-India coverage has not been verified.

**Settings** (environment variables, defaults shown; invalid values fall back to the default):

| Variable | Default | Meaning |
|---|---|---|
| `CPCB_TIMEOUT_SECONDS` | `30` | Read timeout per request |
| `CPCB_CONNECT_TIMEOUT_SECONDS` | `10` | Time allowed to open a connection |
| `CPCB_MAX_RETRIES` | `2` | Retries per page after the first try |
| `CPCB_MAX_TOTAL_RETRIES` | `6` | Retries across the whole download |
| `CPCB_TOTAL_BUDGET_SECONDS` | `60` | Time limit for the whole download |
| `CPCB_RETRY_BACKOFF_SECONDS` | `0.5` | First pause before a retry (doubles each time) |
| `CPCB_CACHE_TTL_SECONDS` | `900` | Cache lifetime (0 disables caching) |
| `OPEN_METEO_FALLBACK_ENABLED` | `true` | Enable Open-Meteo only when usable CPCB data is unavailable |
| `OPEN_METEO_TIMEOUT_SECONDS` | `5` | Open-Meteo fallback timeout per request |
| `OPEN_METEO_CACHE_TTL_SECONDS` | `900` | Successful model-response cache lifetime (0 disables caching) |
| `OPEN_METEO_CACHE_MAX_ENTRIES` | `128` | Maximum rounded-location entries in the independent model cache |
| `OVERPASS_API_URL` | `https://overpass-api.de/api/interpreter` | Public Overpass endpoint |
| `OVERPASS_HTTP_TIMEOUT_SECONDS` | `30` | HTTP timeout for an Overpass request |
| `OVERPASS_QUERY_TIMEOUT_SECONDS` | `25` | Timeout requested from the Overpass server |
| `OVERPASS_CACHE_TTL_SECONDS` | `300` | Successful raw-response cache lifetime |
| `OVERPASS_CACHE_MAX_ENTRIES` | `128` | Maximum rounded-location/radius cache entries |
| `GROUND_DEFAULT_RADIUS_KM` | `8` | Default nearby-ground search radius |
| `GROUND_MAX_RADIUS_KM` | `25` | Maximum accepted nearby-ground radius |
| `GROUND_MAX_RESULTS` | `100` | Maximum grounds returned per request |
| `CURATED_GROUND_DATASET_PATH` | unset | Optional curated JSON fallback dataset path |

The 30 s / 10 s / 60 s defaults are reasonable guesses, not measurements of the live API's latency. If a full download normally takes longer than the 60-second budget, every request will fail with a 504 until you raise `CPCB_TOTAL_BUDGET_SECONDS`.

**Logging.** Retries are logged as counts and a fixed phrase (for example "timed out" or "returned HTTP status 503"). URLs, parameters and exception text are never logged, because the URL contains the API key.

## Field names the parser accepts

Each CPCB row is one station + one pollutant. All values arrive as text.

| Meaning | Live field (preferred) | Older alias (still accepted) |
|---|---|---|
| Average | `avg_value` | `pollutant_avg` |
| Minimum | `min_value` | `pollutant_min` |
| Maximum | `max_value` | `pollutant_max` |
| Unit | *(not in live rows)* | `pollutant_unit` / `unit`, only if present |

Other fields read: `country`, `state`, `city`, `station`, `last_update`, `latitude`, `longitude`, `pollutant_id`.

If both formats appear in one row, the live name wins. If a live value is `NA` or unusable but its alias holds a valid number, the alias is used. Otherwise the value stays `null`.

## How messy data is handled

| Problem | What happens |
|---|---|
| Value is `NA`, blank, text, infinite or negative | Becomes `null`; `available: false` with a `note`. Never `0`. |
| Feed gives no unit (live rows have no unit field; older descriptions used `NA`) | `unit: null` plus a warning. **No unit is guessed or converted.** A unit is only returned if a row explicitly carries one. |
| Reading older than 3 hours | Returned, but `is_stale: true` and a warning. |
| Reading older than 24 hours | Excluded (treated as no data). |
| Timestamp missing, unparseable or in the future | Reading kept, `is_stale: null`, warning that freshness is unverified. |
| `min > max`, or average outside min–max | Kept, with `quality_flags`. |
| Same station and pollutant appears twice | Newest row wins. |
| Nearest station has nothing usable | Next-nearest station within range is tried. |
| Download hit the page cap, or fewer rows than the dataset's `total` | `coverage.possibly_truncated: true` plus a warning. |

Thresholds live in `app/config.py` (`stale_after_minutes`, `max_age_minutes`).

## What is verified and what is not

"Verified" below means **you observed it when testing the live data.gov.in API** and told me; I could not contact the API myself, and this backend has not been run end to end against it.

### Verified against the live API (as reported)

- **Row field names:** `country`, `state`, `city`, `station`, `last_update`, `latitude`, `longitude`, `pollutant_id`, `min_value`, `max_value`, `avg_value`.
- **Coordinates are present** in live rows (as text, e.g. `"24.792403"`). The earlier worry that the feed had no latitude/longitude does not apply to the rows you tested.
- **Values are text** (e.g. `"20"`), and `last_update` looks like `19-12-2026 01:00:00` (day-month-year).
- **`OZONE`** is a `pollutant_id` spelling that occurs.
- **No unit field** appeared in the record you shared, so the backend reports `unit: null` and does not guess one.

This is covered by an automated test that uses the structure of one real record. A test of structure is not proof about the rest of the dataset.

### Still unverified

1. **Resource ID.** `3b01bcb8-0b14-4abf-b6f2-c1bfd384ba69` came from tutorials. Confirm it is the one you tested, or override with `CPCB_RESOURCE_ID`.
2. **Other `pollutant_id` spellings** (`PM2.5`, `PM10`, `NO2`, `SO2`, `CO`, `NH3`...). Only `OZONE` is confirmed. Unknown ids are ignored and listed in `warnings`.
3. **Units.** The feed does not say what unit the numbers are in. Until CPCB documents it, values are returned without units and must not be converted or labelled by the frontend.
4. **Meaning of min/max/avg.** Not documented (last hour? longer window?). Treat them as a snapshot, which is why no AQI is computed.
5. **Timezone.** `last_update` is assumed to be IST (UTC+05:30).
6. **Paging.** The code assumes `limit`/`offset` work and the response has `records` (and ideally `total`).
7. **Coverage.** Only a 500-record sample has been downloaded. Complete Pan-India station coverage is **not** verified, and city coverage (for example Bhopal or Kanpur) is unconfirmed.
8. **Live behaviour of this backend** (rate limits, typical latency, response sizes) has not been observed. The retry, timeout and budget defaults are untested against the real API; the retry tests use a fake server.

A quick way to inspect the real shape without this backend (the key stays in an environment variable):

```bash
curl -g -s "https://api.data.gov.in/resource/3b01bcb8-0b14-4abf-b6f2-c1bfd384ba69?api-key=$DATA_GOV_IN_API_KEY&format=json&limit=5" | head -c 2000
```

## Security

- The key comes **only** from the `DATA_GOV_IN_API_KEY` environment variable (or the git-ignored `backend/.env`).
- data.gov.in takes the key as a URL query parameter, so every request URL contains the secret. The code therefore never logs URLs, never copies exception text into responses, and pins the `httpx` loggers to WARNING. A test fails if the key ever appears in a response or log.
- `GET /health` reveals only `true`/`false` for "key configured".
- Never commit `.env`. If you ever do, revoke the key in data.gov.in and create a new one.

## Not built yet (deliberately)

- Official CPCB AQI. Needs stored hourly history for 24-hour/8-hour averages (planned: scheduled fetch, then a database).
- Weather and hourly forecast data (the frontend still uses Open-Meteo directly for those features).
- Accounts, deployment, AWS resources.
- Frontend changes. The frontend does not call this backend yet.
