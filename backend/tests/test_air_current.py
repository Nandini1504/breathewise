"""Tests for GET /air/current. All upstream data is synthetic (see helpers.py)."""

import logging

import httpx

from app.config import Settings

from .helpers import (
    LIVE_SAMPLE_RECORD,
    QUERY,
    SENTINEL_KEY,
    call_air,
    make_client,
    make_open_meteo_client,
    records_handler,
    row,
)


OPEN_METEO_PAYLOAD = {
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
    },
}


def open_meteo_handler(request):
    return httpx.Response(200, json=OPEN_METEO_PAYLOAD)


# --------------------------------------------------------------------------
# Happy path and honesty rules
# --------------------------------------------------------------------------

def test_returns_nearest_station_with_core_pollutants():
    records = [
        row("Far Station", "PM10", "10", lat="27.5000", lon="80.3000"),  # ~117 km away
        row("Test Station A", "PM10", "93"),
        row("Test Station A", "PM2.5", "61"),
    ]
    response = call_air(make_client(records_handler(records)), **QUERY, max_distance_km=25)
    body = response.json()

    assert response.status_code == 200
    assert body["status"] == "ok"
    assert body["station"]["name"] == "Test Station A"
    assert body["station"]["distance_km"] < 5
    assert body["pollutants"]["pm10"]["average"] == 93.0
    assert body["pollutants"]["pm2_5"]["average"] == 61.0
    # Always present, even when missing:
    for key in ("carbon_monoxide", "nitrogen_dioxide", "sulphur_dioxide", "ozone"):
        assert body["pollutants"][key]["available"] is False
        assert body["pollutants"][key]["average"] is None


def test_never_calculates_an_aqi_and_never_claims_model_data():
    records = [row("Test Station A", "PM10", "93")]
    body = call_air(make_client(records_handler(records)), **QUERY).json()

    assert body["aqi"]["available"] is False
    assert body["aqi"]["value"] is None
    assert "No AQI is calculated" in body["aqi"]["reason"]
    assert body["source"]["kind"] == "station_measurement"
    assert "no model estimates" in body["source"]["note"]


def test_cpcb_success_does_not_call_open_meteo():
    calls = []

    def fallback_handler(request):
        calls.append(1)
        return httpx.Response(200, json=OPEN_METEO_PAYLOAD)

    body = call_air(
        make_client(records_handler([row("Test Station A", "PM10", "93")])),
        open_meteo_client=make_open_meteo_client(fallback_handler),
        **QUERY,
    ).json()

    assert body["status"] == "ok"
    assert body["source"]["kind"] == "station_measurement"
    assert calls == []


def test_no_nearby_station_uses_model_estimate_with_precise_reason():
    records = [row("Far Station", "PM10", "10", lat="27.5000", lon="80.3000")]
    body = call_air(
        make_client(records_handler(records)),
        open_meteo_client=make_open_meteo_client(open_meteo_handler),
        **QUERY,
        max_distance_km=25,
    ).json()

    assert body["status"] == "model_estimate"
    assert body["source"]["kind"] == "model_estimate"
    assert body["fallback"] == {
        "used": True,
        "reason": "no_nearby_station",
        "cpcb_status": "no_station_in_range",
    }
    assert body["station"] is None
    assert body["observed_at"] is None
    assert body["age_minutes"] is None
    assert body["is_stale"] is None
    assert body["estimate"]["provider"] == "Open-Meteo"
    assert body["estimate"]["valid_at"] == "2026-12-19T12:00:00Z"
    assert body["estimate"]["grid_latitude"] == 23.2599
    assert body["estimate"]["grid_longitude"] == 77.4126
    assert "Open-Meteo" in body["estimate"]["attribution"]
    assert "CAMS" in body["estimate"]["attribution"]
    assert body["pollutants"]["pm10"]["value"] == 30.2
    assert body["pollutants"]["pm10"]["average"] is None
    assert body["pollutants"]["pm10"]["minimum"] is None
    assert body["pollutants"]["pm10"]["maximum"] is None
    assert body["aqi"]["standard"] == "US AQI"
    assert body["aqi"]["value"] == 52
    assert "not CPCB NAQI" in body["aqi"]["reason"]


def test_stale_cpcb_station_triggers_model_estimate():
    records = [row("Test Station A", "PM10", "93", minutes_ago=200)]
    body = call_air(
        make_client(records_handler(records)),
        open_meteo_client=make_open_meteo_client(open_meteo_handler),
        **QUERY,
    ).json()

    assert body["status"] == "model_estimate"
    assert body["fallback"]["reason"] == "no_recent_data"
    assert body["fallback"]["cpcb_status"] == "no_recent_data"


def test_empty_cpcb_feed_triggers_model_estimate_with_no_data_reason():
    body = call_air(
        make_client(records_handler([])),
        open_meteo_client=make_open_meteo_client(open_meteo_handler),
        **QUERY,
    ).json()

    assert body["status"] == "model_estimate"
    assert body["fallback"]["reason"] == "no_data"
    assert body["fallback"]["cpcb_status"] == "no_data"


def test_cpcb_timeout_triggers_model_estimate_with_upstream_reason():
    def timeout_handler(request):
        raise httpx.ReadTimeout("timed out", request=request)

    body = call_air(
        make_client(timeout_handler),
        open_meteo_client=make_open_meteo_client(open_meteo_handler),
        **QUERY,
    ).json()

    assert body["status"] == "model_estimate"
    assert body["fallback"]["reason"] == "timeout_or_upstream_failure"
    assert body["fallback"]["cpcb_status"] is None


def test_fallback_failure_preserves_cpcb_no_data_status():
    body = call_air(
        make_client(records_handler([])),
        open_meteo_client=make_open_meteo_client(
            lambda request: httpx.Response(503)
        ),
        **QUERY,
    ).json()

    assert body["status"] == "no_data"
    assert body["source"]["kind"] == "station_measurement"


def test_malformed_fallback_preserves_cpcb_timeout_error():
    def timeout_handler(request):
        raise httpx.ReadTimeout("timed out", request=request)

    malformed_payload = dict(OPEN_METEO_PAYLOAD)
    malformed_payload["current"] = dict(
        OPEN_METEO_PAYLOAD["current"], time="not-a-time"
    )
    response = call_air(
        make_client(timeout_handler),
        open_meteo_client=make_open_meteo_client(
            lambda request: httpx.Response(200, json=malformed_payload)
        ),
        **QUERY,
    )

    assert response.status_code == 504
    assert response.json()["error"]["code"] == "upstream_timeout"


def test_fallback_disabled_preserves_no_data_status():
    settings = Settings(open_meteo_fallback_enabled=False)
    body = call_air(
        make_client(records_handler([])), settings=settings, **QUERY
    ).json()

    assert body["status"] == "no_data"
    assert body["source"]["kind"] == "station_measurement"


def test_coverage_is_not_overstated():
    records = [row("Test Station A", "PM10", "93")]
    body = call_air(make_client(records_handler(records)), **QUERY).json()

    assert "NOT been verified" in body["coverage"]["note"]
    assert body["coverage"]["records_fetched"] == 1
    assert body["coverage"]["stations_in_feed"] == 1


# --------------------------------------------------------------------------
# Missing / stale / odd values
# --------------------------------------------------------------------------

def test_na_average_is_unavailable_not_zero():
    records = [row("Test Station A", "PM10", "93"), row("Test Station A", "PM2.5", "NA")]
    body = call_air(make_client(records_handler(records)), **QUERY).json()

    pm25 = body["pollutants"]["pm2_5"]
    assert pm25["available"] is False
    assert pm25["average"] is None
    assert "No numeric average" in pm25["note"]


def test_no_unit_in_feed_gives_null_unit_with_a_warning():
    """Live rows have no unit field: unit must be null, never guessed."""
    records = [row("Test Station A", "PM10", "93")]  # no unit key at all
    assert "pollutant_unit" not in records[0] and "unit" not in records[0]
    body = call_air(make_client(records_handler(records)), **QUERY).json()

    assert body["pollutants"]["pm10"]["unit"] is None
    assert any("did not provide measurement units" in w for w in body["warnings"])


def test_na_unit_is_still_null():
    records = [row("Test Station A", "PM10", "93", legacy_fields=True, unit="NA")]
    body = call_air(make_client(records_handler(records)), **QUERY).json()

    assert body["pollutants"]["pm10"]["unit"] is None


def test_unit_is_passed_through_only_if_the_feed_supplies_one():
    records = [row("Test Station A", "PM10", "93", unit="ug/m3")]
    body = call_air(make_client(records_handler(records)), **QUERY).json()

    assert body["pollutants"]["pm10"]["unit"] == "ug/m3"
    assert not any("did not provide measurement units" in w for w in body["warnings"])


# --------------------------------------------------------------------------
# Live field names vs older aliases, end to end
# --------------------------------------------------------------------------

def test_endpoint_works_with_live_field_names():
    records = [row("Test Station A", "PM10", "93", mn="57", mx="136")]
    body = call_air(make_client(records_handler(records)), **QUERY).json()

    pm10 = body["pollutants"]["pm10"]
    assert (pm10["average"], pm10["minimum"], pm10["maximum"]) == (93.0, 57.0, 136.0)


def test_endpoint_works_with_legacy_field_names():
    records = [row("Test Station A", "PM10", "93", mn="57", mx="136", legacy_fields=True)]
    body = call_air(make_client(records_handler(records)), **QUERY).json()

    pm10 = body["pollutants"]["pm10"]
    assert (pm10["average"], pm10["minimum"], pm10["maximum"]) == (93.0, 57.0, 136.0)


def test_live_sample_structure_end_to_end():
    """The real-response structure, queried from near Gaya (coords as text)."""
    record = dict(LIVE_SAMPLE_RECORD)
    # The sample's timestamp is a fixed past date, so make it fresh for this test.
    from .helpers import stamp

    record["last_update"] = stamp(20)
    body = call_air(
        make_client(records_handler([record])), latitude=24.80, longitude=84.99
    ).json()

    assert body["status"] == "ok"
    assert body["station"]["name"] == "Kareemganj, Gaya - BSPCB"
    assert body["station"]["state"] == "Bihar"
    ozone = body["pollutants"]["ozone"]
    assert (ozone["average"], ozone["minimum"], ozone["maximum"]) == (20.0, 18.0, 22.0)
    assert ozone["unit"] is None
    assert body["aqi"]["available"] is False


def test_stale_reading_is_flagged_but_returned_when_fallback_disabled():
    records = [row("Test Station A", "PM10", "93", minutes_ago=200)]  # > 180 min
    settings = Settings(open_meteo_fallback_enabled=False)
    body = call_air(
        make_client(records_handler(records)), settings=settings, **QUERY
    ).json()

    assert body["status"] == "ok"
    assert body["is_stale"] is True
    assert body["pollutants"]["pm10"]["is_stale"] is True
    assert body["pollutants"]["pm10"]["available"] is True


def test_fresh_reading_is_not_stale():
    records = [row("Test Station A", "PM10", "93", minutes_ago=20)]
    body = call_air(make_client(records_handler(records)), **QUERY).json()

    assert body["is_stale"] is False
    assert 15 <= body["age_minutes"] <= 30


def test_reading_older_than_24h_is_excluded():
    records = [row("Test Station A", "PM10", "93", minutes_ago=1500)]
    body = call_air(make_client(records_handler(records)), **QUERY).json()

    assert body["status"] == "no_recent_data"
    assert body["station"] is None
    assert body["pollutants"] == {}


def test_unparseable_timestamp_is_kept_but_freshness_unverified():
    bad = row("Test Station A", "PM10", "93")
    bad["last_update"] = "garbage"
    body = call_air(make_client(records_handler([bad])), **QUERY).json()

    assert body["status"] == "ok"
    assert body["is_stale"] is None
    assert any("freshness could not be verified" in w for w in body["warnings"])


def test_falls_back_to_next_station_when_nearest_has_no_usable_data():
    records = [
        row("Near Empty Station", "PM10", "NA", lat="26.4500", lon="80.3320"),
        row("Farther Good Station", "PM10", "70", lat="26.5000", lon="80.3500"),
    ]
    body = call_air(make_client(records_handler(records)), **QUERY).json()

    assert body["status"] == "ok"
    assert body["station"]["name"] == "Farther Good Station"


def test_inconsistent_min_max_is_flagged():
    records = [row("Test Station A", "PM10", "500", mn="100", mx="50")]
    body = call_air(make_client(records_handler(records)), **QUERY).json()

    assert "min_greater_than_max" in body["pollutants"]["pm10"]["quality_flags"]


# --------------------------------------------------------------------------
# Location outcomes
# --------------------------------------------------------------------------

def test_no_station_in_range():
    records = [row("Far Station", "PM10", "10", lat="27.5000", lon="80.3000")]
    body = call_air(make_client(records_handler(records)), **QUERY, max_distance_km=25).json()

    assert body["status"] == "no_station_in_range"
    assert body["station"] is None
    assert body["coverage"]["nearest_station_distance_km"] > 100


def test_stations_without_coordinates():
    records = [row("Test Station A", "PM10", "93", lat=None, lon=None)]
    body = call_air(make_client(records_handler(records)), **QUERY).json()

    assert body["status"] == "no_station_coordinates"
    assert body["coverage"]["stations_in_feed"] == 1
    assert body["coverage"]["stations_with_coordinates"] == 0


def test_empty_feed():
    body = call_air(make_client(records_handler([])), **QUERY).json()
    assert body["status"] == "no_data"


# --------------------------------------------------------------------------
# Paging and caching
# --------------------------------------------------------------------------

def test_pages_through_all_records():
    records = [row("Test Station A", p, "50") for p in ("PM10", "PM2.5", "NO2", "SO2", "CO")]
    client = make_client(records_handler(records, total=5), page_size=2)
    body = call_air(client, **QUERY).json()

    assert body["coverage"]["pages_fetched"] == 3
    assert body["coverage"]["records_fetched"] == 5
    assert body["coverage"]["records_total_reported"] == 5
    assert body["coverage"]["possibly_truncated"] is False


def test_page_cap_marks_result_as_possibly_truncated():
    records = [row("Test Station A", p, "50") for p in ("PM10", "PM2.5", "NO2", "SO2", "CO")]
    client = make_client(records_handler(records, total=5), page_size=2, max_pages=2)
    body = call_air(client, **QUERY).json()

    assert body["coverage"]["pages_fetched"] == 2
    assert body["coverage"]["possibly_truncated"] is True
    assert any("Not every record" in w for w in body["warnings"])


def test_results_are_cached_between_requests():
    calls = []
    inner = records_handler([row("Test Station A", "PM10", "93")])

    def counting_handler(request):
        calls.append(1)
        return inner(request)

    client = make_client(counting_handler, cache_ttl_seconds=60)
    call_air(client, **QUERY)
    call_air(client, **QUERY)
    assert len(calls) == 1


# --------------------------------------------------------------------------
# Errors (and never leaking the key)
# --------------------------------------------------------------------------

def test_missing_api_key_gives_503_and_makes_no_request():
    calls = []
    fallback_calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(200, json={"records": []})

    def fallback_handler(request):
        fallback_calls.append(1)
        return httpx.Response(200, json=OPEN_METEO_PAYLOAD)

    response = call_air(
        make_client(handler, api_key=None),
        open_meteo_client=make_open_meteo_client(fallback_handler),
        **QUERY,
    )

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "api_key_not_configured"
    assert "DATA_GOV_IN_API_KEY" in response.json()["error"]["message"]
    assert calls == []
    assert fallback_calls == []


def test_rejected_key_gives_502_without_fallback():
    fallback_calls = []

    def fallback_handler(request):
        fallback_calls.append(1)
        return httpx.Response(200, json=OPEN_METEO_PAYLOAD)

    handler = lambda request: httpx.Response(401, json={"error": "nope"})  # noqa: E731
    response = call_air(
        make_client(handler),
        open_meteo_client=make_open_meteo_client(fallback_handler),
        **QUERY,
    )

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "upstream_rejected_key"
    assert fallback_calls == []


def test_rate_limit_gives_503():
    handler = lambda request: httpx.Response(429)  # noqa: E731
    response = call_air(make_client(handler), **QUERY)

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "upstream_rate_limited"


def test_upstream_server_error_gives_502():
    handler = lambda request: httpx.Response(500, text="boom")  # noqa: E731
    response = call_air(make_client(handler), **QUERY)

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "upstream_error"
    assert "500" in response.json()["error"]["message"]


def test_timeout_gives_504():
    def handler(request):
        raise httpx.ReadTimeout("took too long", request=request)

    response = call_air(make_client(handler), **QUERY)

    assert response.status_code == 504
    assert response.json()["error"]["code"] == "upstream_timeout"


def test_fallback_disabled_preserves_timeout_error():
    def handler(request):
        raise httpx.ReadTimeout("took too long", request=request)

    settings = Settings(open_meteo_fallback_enabled=False)
    response = call_air(make_client(handler), settings=settings, **QUERY)

    assert response.status_code == 504
    assert response.json()["error"]["code"] == "upstream_timeout"


def test_cpcb_rate_limit_uses_model_estimate():
    handler = lambda request: httpx.Response(429)  # noqa: E731
    body = call_air(
        make_client(handler),
        open_meteo_client=make_open_meteo_client(open_meteo_handler),
        **QUERY,
    ).json()

    assert body["status"] == "model_estimate"
    assert body["fallback"]["reason"] == "timeout_or_upstream_failure"


def test_invalid_json_gives_502():
    handler = lambda request: httpx.Response(200, text="<html>not json</html>")  # noqa: E731
    response = call_air(make_client(handler), **QUERY)

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "upstream_bad_response"


def test_missing_records_list_gives_502():
    handler = lambda request: httpx.Response(200, json={"status": "error"})  # noqa: E731
    response = call_air(make_client(handler), **QUERY)

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "upstream_bad_response"


def test_api_key_never_appears_in_responses_or_logs(caplog):
    """The key travels in the request URL; make sure it never escapes."""
    caplog.set_level(logging.DEBUG)

    def leaky_handler(request):
        # Simulates a network error whose text contains the full URL (and key).
        raise httpx.ConnectError(f"cannot connect to {request.url}", request=request)

    failing = call_air(make_client(leaky_handler), **QUERY)
    rejected = call_air(
        make_client(lambda request: httpx.Response(401, text=str(request.url))), **QUERY
    )
    working = call_air(
        make_client(records_handler([row("Test Station A", "PM10", "93")])), **QUERY
    )

    assert failing.status_code == 502
    for response in (failing, rejected, working):
        assert SENTINEL_KEY not in response.text
    assert SENTINEL_KEY not in caplog.text


# --------------------------------------------------------------------------
# Input validation
# --------------------------------------------------------------------------

def test_invalid_query_parameters_are_rejected():
    client = make_client(records_handler([]))

    assert call_air(client, latitude=100, longitude=80).status_code == 422
    assert call_air(client, latitude=26, longitude=200).status_code == 422
    assert call_air(client, latitude=26).status_code == 422  # longitude missing
    assert call_air(client, **QUERY, max_distance_km=0).status_code == 422
    assert call_air(client, **QUERY, max_distance_km=500).status_code == 422
