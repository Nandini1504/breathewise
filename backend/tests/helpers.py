"""Shared test helpers.

IMPORTANT: apart from LIVE_SAMPLE_RECORD (a structure check), every record
below is SYNTHETIC test data ("Test Station A" in "Testville"). None of it is
current CPCB data, and no test contacts the network:
the data.gov.in client is wired to an in-memory fake (httpx.MockTransport).
"""

from datetime import datetime, timedelta

import httpx
from fastapi.testclient import TestClient

from app.config import Settings
from app.dependencies import (
    get_cpcb_client,
    get_ground_source,
    get_open_meteo_client,
    get_settings,
)
from app.main import create_app
from app.services.cpcb_client import CpcbClient
from app.services.open_meteo_client import OpenMeteoClient
from app.services.overpass_client import OverpassClient
from app.services.overpass_ground_source import OverpassGroundSource
from app.services.curated_ground_source import CuratedGroundSource
from app.services.ground_source_selector import GroundSourceSelector
from app.services.cpcb_parser import IST

# A fake key. Tests check this exact text never appears in responses or logs.
SENTINEL_KEY = "sentinel-secret-key-do-not-leak-0123456789"

# Query point used by most tests (the frontend's default city centre).
QUERY = {"latitude": 26.4499, "longitude": 80.3319}


def stamp(minutes_ago: int = 0) -> str:
    """A `last_update` string in the dataset's format, N minutes in the past (IST)."""
    moment = datetime.now(IST) - timedelta(minutes=minutes_ago)
    return moment.strftime("%d-%m-%Y %H:%M:%S")


def row(
    station: str = "Test Station A",
    pollutant: str = "PM10",
    avg="93",
    *,
    city: str = "Testville",
    state: str = "Test_State",
    minutes_ago: int = 30,
    lat: str | None = "26.4600",
    lon: str | None = "80.3300",
    unit: str | None = None,
    mn="57",
    mx="136",
    legacy_fields: bool = False,
) -> dict:
    """Build one synthetic data.gov.in-style record.

    By default the record uses the LIVE field names (avg_value, min_value,
    max_value) and has NO unit, just like the real API. Pass
    `legacy_fields=True` for the older `pollutant_*` names.
    `unit` is only added to the record when you pass one.
    """
    record = {
        "country": "India",
        "state": state,
        "city": city,
        "station": station,
        "last_update": stamp(minutes_ago),
        "pollutant_id": pollutant,
    }
    if legacy_fields:
        record.update(pollutant_min=mn, pollutant_max=mx, pollutant_avg=avg)
        if unit is not None:
            record["pollutant_unit"] = unit
    else:
        record.update(min_value=mn, max_value=mx, avg_value=avg)
        if unit is not None:
            record["unit"] = unit
    if lat is not None:
        record["latitude"] = lat
    if lon is not None:
        record["longitude"] = lon
    return record


# One record in the exact shape reported from testing the live API.
# (Station/values copied from the sample you supplied; used only as a
# structural test fixture, not as current data.)
LIVE_SAMPLE_RECORD = {
    "country": "India",
    "state": "Bihar",
    "city": "Gaya",
    "station": "Kareemganj, Gaya - BSPCB",
    "last_update": "19-12-2026 01:00:00",
    "latitude": "24.792403",
    "longitude": "84.992416",
    "pollutant_id": "OZONE",
    "min_value": "18",
    "max_value": "22",
    "avg_value": "20",
}


def records_handler(records: list[dict], total: int | None = None):
    """A fake data.gov.in server that pages through `records` like the real one."""

    def handler(request: httpx.Request) -> httpx.Response:
        offset = int(request.url.params["offset"])
        limit = int(request.url.params["limit"])
        page = records[offset : offset + limit]
        body = {"count": len(page), "records": page}
        if total is not None:
            body["total"] = total
        return httpx.Response(200, json=body)

    return handler


def scripted_handler(*steps):
    """A fake server that answers each call with the next scripted step.

    Each step is either an httpx.Response or a function `f(request)` that
    returns a Response or raises. The LAST step repeats if more calls arrive.
    `handler.calls` counts how many requests were made.
    """

    def handler(request: httpx.Request) -> httpx.Response:
        step = steps[min(len(handler.calls), len(steps) - 1)]
        handler.calls.append(request)
        return step(request) if callable(step) else step

    handler.calls = []
    return handler


def raises(exception_class, message: str = "boom"):
    """A scripted step that raises an httpx error (e.g. raises(httpx.ReadTimeout))."""

    def step(request: httpx.Request):
        raise exception_class(message, request=request)

    return step


def ok_page(records: list[dict], total: int | None = None) -> httpx.Response:
    """A successful data.gov.in page."""
    body = {"count": len(records), "records": records}
    if total is not None:
        body["total"] = total
    return httpx.Response(200, json=body)


class SleepRecorder:
    """Stands in for asyncio.sleep so tests never really wait."""

    def __init__(self) -> None:
        self.delays: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.delays.append(seconds)


def make_client(handler, **overrides) -> CpcbClient:
    """A CpcbClient wired to a fake transport. No real network access.

    Backoff is 0 and sleeping is faked unless a test says otherwise, so retry
    tests run instantly. Pass `sleep=` / `clock=` to observe or control them.
    """
    api_key = overrides.pop("api_key", SENTINEL_KEY)
    sleep = overrides.pop("sleep", SleepRecorder())
    clock = overrides.pop("clock", None)
    overrides.setdefault("cache_ttl_seconds", 0)
    overrides.setdefault("retry_backoff_seconds", 0.0)
    settings = Settings(api_key=api_key, **overrides)
    extra = {"clock": clock} if clock is not None else {}
    return CpcbClient(settings, transport=httpx.MockTransport(handler), sleep=sleep, **extra)


def make_open_meteo_client(handler, **overrides) -> OpenMeteoClient:
    """Build an Open-Meteo client backed by an in-memory transport."""
    clock = overrides.pop("clock", None)
    settings = Settings(**overrides)
    extra = {"clock": clock} if clock is not None else {}
    return OpenMeteoClient(
        settings,
        transport=httpx.MockTransport(handler),
        **extra,
    )


def make_overpass_client(handler, **overrides) -> OverpassClient:
    """Build an Overpass client backed by an in-memory transport."""
    clock = overrides.pop("clock", None)
    settings = Settings(**overrides)
    extra = {"clock": clock} if clock is not None else {}
    return OverpassClient(
        settings,
        transport=httpx.MockTransport(handler),
        **extra,
    )


def call_air(
    client: CpcbClient,
    *,
    open_meteo_client: OpenMeteoClient | None = None,
    settings: Settings | None = None,
    **params,
):
    """GET /air/current with all upstream clients mocked."""
    if open_meteo_client is None:
        open_meteo_client = make_open_meteo_client(
            lambda request: httpx.Response(503)
        )

    app = create_app()
    app.dependency_overrides[get_cpcb_client] = lambda: client
    app.dependency_overrides[get_open_meteo_client] = lambda: open_meteo_client
    if settings is not None:
        app.dependency_overrides[get_settings] = lambda: settings
    with TestClient(app) as test_client:
        return test_client.get("/air/current", params=params)


def call_grounds(
    client: OverpassClient,
    *,
    settings: Settings | None = None,
    **params,
):
    """GET /grounds/nearby with the upstream client mocked."""
    app = create_app()
    curated_path = (
        settings.curated_ground_dataset_path if settings is not None else None
    )
    source = GroundSourceSelector(
        live_source=OverpassGroundSource(client),
        curated_source=CuratedGroundSource(curated_path),
    )
    app.dependency_overrides[get_ground_source] = lambda: source
    if settings is not None:
        app.dependency_overrides[get_settings] = lambda: settings
    with TestClient(app) as test_client:
        return test_client.get("/grounds/nearby", params=params)


def call_ground_source(
    source,
    *,
    settings: Settings | None = None,
    **params,
):
    """GET /grounds/nearby with a complete source selector mocked."""
    app = create_app()
    app.dependency_overrides[get_ground_source] = lambda: source
    if settings is not None:
        app.dependency_overrides[get_settings] = lambda: settings
    with TestClient(app) as test_client:
        return test_client.get("/grounds/nearby", params=params)
