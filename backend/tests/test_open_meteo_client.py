"""MockTransport tests for the Open-Meteo Air Quality client."""

import asyncio
import json

import httpx
import pytest

from app.services.open_meteo_client import (
    OpenMeteoUnavailableError,
)

from .helpers import make_open_meteo_client


PAYLOAD = {
    "latitude": 23.2599,
    "longitude": 77.4126,
    "current": {
        "time": "2026-12-19T12:00:00Z",
        "pm10": 30.2,
        "pm2_5": 18.4,
        "carbon_monoxide": 210.0,
        "nitrogen_dioxide": 12.5,
        "sulphur_dioxide": 3.2,
        "ozone": 44.1,
        "us_aqi": 52,
    },
    "current_units": {
        "pm10": "μg/m³",
        "pm2_5": "μg/m³",
        "carbon_monoxide": "μg/m³",
        "nitrogen_dioxide": "μg/m³",
        "sulphur_dioxide": "μg/m³",
        "ozone": "μg/m³",
        "us_aqi": "U.S. AQI",
    },
}


def test_request_parameters_and_current_values_are_parsed():
    seen = {}

    def handler(request):
        seen["url"] = request.url
        return httpx.Response(200, json=PAYLOAD)

    result = asyncio.run(
        make_open_meteo_client(handler).get_estimate(23.2599, 77.4126)
    )

    assert seen["url"].host == "air-quality-api.open-meteo.com"
    assert seen["url"].params["latitude"] == "23.2599"
    assert seen["url"].params["longitude"] == "77.4126"
    assert seen["url"].params["timezone"] == "GMT"
    assert seen["url"].params["timeformat"] == "iso8601"
    assert seen["url"].params["current"] == (
        "pm10,pm2_5,carbon_monoxide,nitrogen_dioxide,"
        "sulphur_dioxide,ozone,us_aqi"
    )
    assert result.values["pm10"] == 30.2
    assert result.values["pm2_5"] == 18.4
    assert result.us_aqi == 52
    assert result.units["pm10"] == "μg/m³"
    assert result.grid_latitude == 23.2599
    assert result.grid_longitude == 77.4126
    assert result.valid_at.tzinfo is not None


def test_missing_or_invalid_current_time_is_unavailable():
    payload = dict(PAYLOAD)
    payload["current"] = dict(PAYLOAD["current"], time="not-a-time")

    client = make_open_meteo_client(
        lambda request: httpx.Response(200, json=payload)
    )

    with pytest.raises(OpenMeteoUnavailableError):
        asyncio.run(client.get_estimate(23.2599, 77.4126))


def test_negative_pollutants_and_us_aqi_are_none():
    payload = dict(PAYLOAD)
    payload["current"] = dict(PAYLOAD["current"])
    payload["current"].update(pm10=-1.0, pm2_5=-0.1, us_aqi=-1)

    result = asyncio.run(
        make_open_meteo_client(
            lambda request: httpx.Response(200, json=payload)
        ).get_estimate(23.2599, 77.4126)
    )

    assert result.values["pm10"] is None
    assert result.values["pm2_5"] is None
    assert result.us_aqi is None


def test_missing_values_remain_none_and_do_not_get_fabricated():
    payload = dict(PAYLOAD)
    payload["current"] = dict(PAYLOAD["current"])
    payload["current"].pop("pm10")
    payload["current"]["pm2_5"] = float("nan")
    payload["current"].pop("us_aqi")

    result = asyncio.run(
        make_open_meteo_client(
            lambda request: httpx.Response(
                200,
                content=json.dumps(payload),
                headers={"content-type": "application/json"},
            )
        ).get_estimate(23.2599, 77.4126)
    )

    assert result.values["pm10"] is None
    assert result.values["pm2_5"] is None
    assert result.us_aqi is None


def test_extreme_numeric_and_timestamp_values_are_unavailable():
    numeric_payload = dict(PAYLOAD)
    numeric_payload["current"] = dict(PAYLOAD["current"])
    numeric_payload["current"]["pm10"] = 10**400

    numeric_result = asyncio.run(
        make_open_meteo_client(
            lambda request: httpx.Response(
                200,
                content=json.dumps(numeric_payload),
                headers={"content-type": "application/json"},
            )
        ).get_estimate(23.2599, 77.4126)
    )
    assert numeric_result.values["pm10"] is None

    timestamp_payload = dict(PAYLOAD)
    timestamp_payload["current"] = dict(
        PAYLOAD["current"], time="9999-12-31T23:59:59-23:59"
    )
    timestamp_client = make_open_meteo_client(
        lambda request: httpx.Response(200, json=timestamp_payload)
    )

    with pytest.raises(OpenMeteoUnavailableError):
        asyncio.run(timestamp_client.get_estimate(23.2599, 77.4126))


def test_cache_hit_uses_one_request_for_same_rounded_location():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(200, json=PAYLOAD)

    client = make_open_meteo_client(handler)
    asyncio.run(client.get_estimate(23.25991, 77.41261))
    asyncio.run(client.get_estimate(23.25994, 77.41264))

    assert len(calls) == 1


def test_cache_expires_after_ttl():
    calls = []
    now = {"t": 0.0}

    def handler(request):
        calls.append(1)
        return httpx.Response(200, json=PAYLOAD)

    client = make_open_meteo_client(
        handler,
        clock=lambda: now["t"],
        open_meteo_cache_ttl_seconds=10,
    )
    asyncio.run(client.get_estimate(23.2599, 77.4126))
    now["t"] = 11.0
    asyncio.run(client.get_estimate(23.2599, 77.4126))

    assert len(calls) == 2


def test_different_locations_have_independent_cache_entries():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(200, json=PAYLOAD)

    client = make_open_meteo_client(handler)
    asyncio.run(client.get_estimate(10.0, 10.0))
    asyncio.run(client.get_estimate(10.1, 10.1))

    assert len(calls) == 2


def test_cache_entry_limit_evicts_oldest_location():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(200, json=PAYLOAD)

    client = make_open_meteo_client(
        handler,
        open_meteo_cache_max_entries=2,
    )
    asyncio.run(client.get_estimate(1.0, 1.0))
    asyncio.run(client.get_estimate(2.0, 2.0))
    asyncio.run(client.get_estimate(3.0, 3.0))
    asyncio.run(client.get_estimate(1.0, 1.0))
    asyncio.run(client.get_estimate(3.0, 3.0))

    assert len(calls) == 4

    asyncio.run(client.get_estimate(2.0, 2.0))
    assert len(calls) == 5


def test_failed_response_is_not_cached():
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(503)
        return httpx.Response(200, json=PAYLOAD)

    client = make_open_meteo_client(handler)

    with pytest.raises(OpenMeteoUnavailableError):
        asyncio.run(client.get_estimate(23.2599, 77.4126))
    asyncio.run(client.get_estimate(23.2599, 77.4126))

    assert len(calls) == 2


def test_malformed_response_is_not_cached():
    calls = []
    malformed = dict(PAYLOAD)
    malformed["current"] = dict(PAYLOAD["current"], time="not-a-time")

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(200, json=malformed)
        return httpx.Response(200, json=PAYLOAD)

    client = make_open_meteo_client(handler)

    with pytest.raises(OpenMeteoUnavailableError):
        asyncio.run(client.get_estimate(23.2599, 77.4126))
    asyncio.run(client.get_estimate(23.2599, 77.4126))

    assert len(calls) == 2


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(503),
        httpx.Response(200, text="not-json"),
        httpx.Response(200, json={"current": {}}),
    ],
)
def test_bad_provider_responses_are_unavailable(response):
    client = make_open_meteo_client(lambda request: response)

    with pytest.raises(OpenMeteoUnavailableError):
        asyncio.run(client.get_estimate(23.2599, 77.4126))
