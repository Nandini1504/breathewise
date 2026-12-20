"""Service tests for source association, evidence, and safety."""

import asyncio
import math
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest

from app.config import Settings
from app.errors import (
    ApiKeyMissingError,
    OverpassTimeoutError,
    UpstreamAuthError,
)
from app.schemas import GroundSource, GroundTags
from app.services.ground_comparison_service import (
    GroundComparisonService,
    _weather_warning,
)
from app.services.ground_source import (
    GroundCandidate,
    GroundSourceResult,
)
from app.services.ground_source_selector import GroundSourceSelector
from app.services.weather_scoring import WeatherInput

from .helpers import make_client, make_open_meteo_client, records_handler, row


OPEN_METEO_PAYLOAD = {
    "latitude": 23.0,
    "longitude": 77.0,
    "current": {
        "time": "2026-12-20T00:00:00Z",
        "pm10": 30.0,
        "pm2_5": 20.0,
        "carbon_monoxide": 200.0,
        "nitrogen_dioxide": 10.0,
        "sulphur_dioxide": 3.0,
        "ozone": 40.0,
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


class FakeGroundSource:
    def __init__(self, candidates=None, result=None, error=None):
        self._candidates = candidates or []
        self._result = result
        self._error = error

    async def get_candidates(self, latitude, longitude, radius_km):
        if self._error:
            raise self._error
        if self._result is not None:
            return self._result
        return GroundSourceResult(
            candidates=self._candidates,
            source=GroundSource(
                kind="live_osm",
                provider="Test OSM",
                retrieved_at=datetime.now(timezone.utc),
                attribution="Test attribution",
                note="Test grounds",
            ),
        )


def candidate(
    ground_id,
    *,
    latitude,
    longitude,
    sport="football",
    verification=None,
):
    class Candidate:
        pass

    item = Candidate()
    item.ground_id = ground_id
    item.legacy_id = None
    item.osm_type = None
    item.osm_id = None
    item.latitude = latitude
    item.longitude = longitude
    item.tags = GroundTags(name=ground_id, sport=sport, leisure="pitch")
    if verification is not None:
        item.field_verification = verification
    return item


def open_meteo_client(payload=OPEN_METEO_PAYLOAD, calls=None):
    def handler(request):
        if calls is not None:
            calls.append(request)
        return httpx.Response(200, json=payload)

    return make_open_meteo_client(handler)


def service(
    candidates,
    *,
    records=None,
    open_meteo=None,
    settings=None,
    ground_source=None,
    cpcb_client=None,
):
    if records is None:
        records = [row("Test Station", "PM10", "93")]
    if open_meteo is None:
        open_meteo = open_meteo_client()
    if ground_source is None:
        ground_source = FakeGroundSource(candidates)
    if cpcb_client is None:
        cpcb_client = make_client(records_handler(records))
    return GroundComparisonService(
        ground_source=ground_source,
        cpcb_client=cpcb_client,
        open_meteo_client=open_meteo,
        settings=settings or Settings(),
    )


def compare(
    instance,
    *,
    now=None,
    weather_by_ground=None,
    max_station_distance_km=25,
):
    return asyncio.run(
        instance.compare(
            latitude=23.0,
            longitude=77.0,
            radius_km=8,
            sport="football",
            max_station_distance_km=max_station_distance_km,
            limit=100,
            now=now,
            weather_by_ground=weather_by_ground,
        )
    )


def weather_input(
    timestamp,
    *,
    temperature_c=20.0,
    relative_humidity_percent=50.0,
    wind_speed=10.0,
    wind_speed_unit="km/h",
    precipitation=0.0,
    precipitation_unit="mm",
):
    return WeatherInput(
        temperature_c=temperature_c,
        relative_humidity_percent=relative_humidity_percent,
        wind_speed=wind_speed,
        wind_speed_unit=wind_speed_unit,
        precipitation=precipitation,
        precipitation_unit=precipitation_unit,
        timestamp=timestamp,
        timestamp_kind="observation",
        source_provenance="Test weather source",
    )


class RaisingCpcbClient:
    def __init__(self, error):
        self.error = error

    async def get_records(self):
        raise self.error


def test_nearest_station_is_selected_relative_to_each_ground():
    candidates = [
        candidate("ground-a", latitude=23.0, longitude=77.0),
        candidate("ground-b", latitude=23.02, longitude=77.02),
    ]
    records = [
        row("Station A", "PM10", "93", lat="23.001", lon="77.001"),
        row("Station B", "PM10", "80", lat="23.021", lon="77.021"),
    ]
    result = compare(service(candidates, records=records))

    assert result.grounds[0].cpcb.station.name == "Station A"
    assert result.grounds[1].cpcb.station.name == "Station B"
    assert result.grounds[0].cpcb.station_to_ground_distance_km <= 0.2
    assert result.grounds[1].cpcb.station_to_ground_distance_km <= 0.3


def test_stale_cpcb_observation_is_preserved_with_age_and_freshness():
    candidates = [candidate("ground", latitude=23.0, longitude=77.0)]
    records = [
        row(
            "Station",
            "PM10",
            "93",
            minutes_ago=200,
            lat="23.001",
            lon="77.001",
        )
    ]
    result = compare(service(candidates, records=records))
    cpcb = result.grounds[0].cpcb

    assert cpcb.is_stale is True
    assert cpcb.age_minutes >= 190
    assert cpcb.observed_at is not None
    assert cpcb.pollutants["pm10"].available is True
    assert cpcb.aqi.available is False
    assert cpcb.aqi.standard == "CPCB NAQI"


@pytest.mark.parametrize(
    "error",
    [ApiKeyMissingError(), UpstreamAuthError()],
)
def test_cpcb_auth_or_config_failure_uses_open_meteo(error):
    candidates = [candidate("ground", latitude=23.0, longitude=77.0)]
    result = compare(
        service(
            candidates,
            cpcb_client=RaisingCpcbClient(error),
        )
    )

    assert result.grounds[0].cpcb is None
    assert result.grounds[0].open_meteo.available is True
    assert result.grounds[0].scores.metrics["air_quality"] is not None
    assert result.sources.cpcb.available is False
    assert result.sources.cpcb.reason == error.message
    assert result.sources.open_meteo.available is True
    assert result.grounds[0].scores.overall.status == "available"


def test_open_meteo_unavailable_preserves_valid_cpcb_observation():
    candidates = [candidate("ground", latitude=23.0, longitude=77.0)]

    def unavailable(request):
        return httpx.Response(503)

    result = compare(
        service(
            candidates,
            records=[row("Station", "PM10", "93", lat="23.001", lon="77.001")],
            open_meteo=make_open_meteo_client(unavailable),
        )
    )
    ground = result.grounds[0]

    assert ground.cpcb is not None
    assert ground.cpcb.station.name == "Station"
    assert ground.cpcb.pollutants["pm10"].available is True
    assert ground.open_meteo.available is False
    assert ground.scores.metrics["air_quality"] is None
    assert ground.scores.overall.status == "insufficient"
    assert ground.scores.overall.value is None
    assert ground.safety.status == "unknown"
    assert ground.recommendation.status == "no_recommendation"


def test_station_outside_max_distance_is_not_associated():
    candidates = [candidate("ground", latitude=23.0, longitude=77.0)]
    records = [
        row(
            "Far Station",
            "PM10",
            "93",
            lat="23.3",
            lon="77.0",
        )
    ]
    result = compare(
        service(candidates, records=records),
        max_station_distance_km=25,
    )

    assert result.grounds[0].cpcb is None
    assert result.grounds[0].open_meteo.available is True
    assert result.grounds[0].scores.overall.status == "available"


def test_cpcb_pollutants_remain_without_units_and_no_pollutant_score():
    candidates = [candidate("ground", latitude=23.0, longitude=77.0)]
    records = [row("Station", "PM10", "93", lat="23.001", lon="77.001")]
    result = compare(service(candidates, records=records))
    ground = result.grounds[0]

    assert ground.cpcb.pollutants["pm10"].unit is None
    assert ground.cpcb.pollutants["pm10"].average == 93
    assert ground.cpcb.aqi.available is False
    assert ground.scores.metrics["air_quality"].details["standard"] == "US AQI"
    assert any("units" in warning for warning in ground.warnings)


def test_open_meteo_grid_estimate_is_separate_from_cpcb_station():
    candidates = [candidate("ground", latitude=23.0, longitude=77.0)]
    records = [row("Station", "PM10", "93", lat="23.001", lon="77.001")]
    result = compare(service(candidates, records=records))
    ground = result.grounds[0]

    assert ground.cpcb.station.name == "Station"
    assert ground.open_meteo.standard == "US AQI"
    assert ground.open_meteo.grid_latitude == 23.0
    assert ground.open_meteo.grid_longitude == 77.0
    assert ground.open_meteo.value == 52


def test_suitability_uses_explicit_evidence_only():
    candidates = [
        candidate("tagged", latitude=23.0, longitude=77.0, sport="football"),
        candidate("potential", latitude=23.01, longitude=77.01, sport="basketball"),
        candidate(
            "verified",
            latitude=23.02,
            longitude=77.02,
            verification={"status": "field_verified", "sport": "football"},
        ),
    ]
    result = compare(service(candidates))

    assert result.grounds[0].suitability.status == "sport_tagged"
    assert result.grounds[1].suitability.status == "potential_unverified"
    assert result.grounds[2].suitability.status == "field_verified"
    assert result.grounds[2].suitability.verified_sport_suitable is True


def test_weather_is_null_and_missing_critical_air_has_no_recommendation():
    candidates = [candidate("ground", latitude=23.0, longitude=77.0)]

    def unavailable(request):
        return httpx.Response(503)

    result = compare(
        service(
            candidates,
            records=[],
            open_meteo=make_open_meteo_client(unavailable),
        )
    )
    ground = result.grounds[0]

    assert ground.scores.metrics["weather_suitability"] is None
    assert ground.scores.overall.status == "insufficient"
    assert ground.scores.overall.value is None
    assert ground.recommendation.status == "no_recommendation"


def test_complete_weather_input_creates_available_weather_metric():
    now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
    candidates = [candidate("ground", latitude=23.0, longitude=77.0)]
    result = compare(
        service(candidates),
        now=now,
        weather_by_ground={"ground": weather_input(now)},
    )
    weather_metric = result.grounds[0].scores.metrics["weather_suitability"]

    assert weather_metric is not None
    assert weather_metric.available is True
    assert weather_metric.value == 100
    assert weather_metric.details["factor_coverage"] == 1
    assert weather_metric.details["missing_factors"] == []


def test_all_complete_weather_does_not_add_unavailable_warning():
    now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
    candidates = [
        candidate("ground-a", latitude=23.0, longitude=77.0),
        candidate("ground-b", latitude=23.01, longitude=77.01),
    ]
    result = compare(
        service(candidates),
        now=now,
        weather_by_ground={
            "ground-a": weather_input(now),
            "ground-b": weather_input(now),
        },
    )

    assert not any("Weather suitability" in warning for warning in result.warnings)


def test_partial_weather_input_preserves_coverage_and_missing_factors():
    now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
    candidates = [candidate("ground", latitude=23.0, longitude=77.0)]
    result = compare(
        service(candidates),
        now=now,
        weather_by_ground={
            "ground": weather_input(
                now,
                wind_speed=None,
                wind_speed_unit=None,
                precipitation=None,
                precipitation_unit=None,
            )
        },
    )
    ground = result.grounds[0]
    weather_metric = ground.scores.metrics["weather_suitability"]

    assert weather_metric is not None
    assert weather_metric.value == 50
    assert weather_metric.details["factor_coverage"] == 0.5
    assert weather_metric.details["missing_factors"] == [
        "wind_speed",
        "precipitation",
    ]
    assert ground.scores.overall.coverage == 0.90
    assert ground.scores.overall.partial_metrics == [
        "weather_suitability"
    ]
    assert ground.scores.overall.invalid_coverage_metrics == []
    assert ground.model_dump()["scores"]["overall"]["partial_metrics"] == [
        "weather_suitability"
    ]
    assert ground.model_dump()["scores"]["overall"][
        "invalid_coverage_metrics"
    ] == []
    assert any(
        "partial" in warning.lower() and "unavailable" not in warning.lower()
        for warning in result.warnings
    )


def test_missing_weather_for_one_ground_does_not_affect_another():
    now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
    candidates = [
        candidate("with-weather", latitude=23.0, longitude=77.0),
        candidate("without-weather", latitude=23.01, longitude=77.01),
    ]
    result = compare(
        service(candidates),
        now=now,
        weather_by_ground={
            "with-weather": weather_input(now),
        },
    )

    assert result.grounds[0].scores.metrics["weather_suitability"] is not None
    assert result.grounds[1].scores.metrics["weather_suitability"] is None
    assert result.grounds[1].scores.overall.missing_metrics == [
        "weather_suitability"
    ]
    assert any(
        "unavailable" in warning.lower()
        for warning in result.warnings
    )


def test_all_missing_weather_adds_unavailable_warning():
    now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
    candidates = [
        candidate("ground-a", latitude=23.0, longitude=77.0),
        candidate("ground-b", latitude=23.01, longitude=77.01),
    ]
    result = compare(
        service(candidates),
        now=now,
        weather_by_ground=None,
    )

    assert all(
        ground.scores.metrics["weather_suitability"] is None
        for ground in result.grounds
    )
    assert any(
        "unavailable" in warning.lower()
        for warning in result.warnings
    )


@pytest.mark.parametrize("coverage", [math.nan, math.inf, -math.inf])
def test_malformed_weather_factor_coverage_is_unavailable(coverage):
    ground = SimpleNamespace(
        scores=SimpleNamespace(
            metrics={
                "weather_suitability": SimpleNamespace(
                    details={"factor_coverage": coverage}
                )
            }
        )
    )

    warning = _weather_warning([ground])

    assert warning == "Weather suitability is unavailable for one or more grounds."


def test_different_ground_ids_receive_different_weather_inputs():
    now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
    candidates = [
        candidate("ground-a", latitude=23.0, longitude=77.0),
        candidate("ground-b", latitude=23.01, longitude=77.01),
    ]
    result = compare(
        service(candidates),
        now=now,
        weather_by_ground={
            "ground-a": weather_input(now),
            "ground-b": weather_input(
                now,
                wind_speed=None,
                wind_speed_unit=None,
                precipitation=None,
                precipitation_unit=None,
            ),
        },
    )

    first = result.grounds[0].scores.metrics["weather_suitability"]
    second = result.grounds[1].scores.metrics["weather_suitability"]
    assert first is not None and first.value == 100
    assert second is not None and second.value == 50
    assert second.details["factor_coverage"] == 0.5


def test_invalid_or_stale_weather_returns_unavailable_without_failing():
    now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
    candidates = [
        candidate("invalid", latitude=23.0, longitude=77.0),
        candidate("stale", latitude=23.01, longitude=77.01),
    ]
    result = compare(
        service(candidates),
        now=now,
        weather_by_ground={
            "invalid": weather_input(
                now,
                wind_speed=10,
                wind_speed_unit="unknown",
            ),
            "stale": weather_input(
                now - timedelta(minutes=181),
            ),
        },
    )

    assert result.grounds[0].scores.metrics["weather_suitability"] is not None
    assert result.grounds[0].scores.metrics["weather_suitability"].details[
        "invalid_factors"
    ] == ["wind_speed"]
    assert result.grounds[1].scores.metrics["weather_suitability"] is None


def test_weather_does_not_change_hazardous_aqi_safety_decision():
    now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
    payload = dict(OPEN_METEO_PAYLOAD)
    payload["current"] = dict(payload["current"], us_aqi=301)
    candidates = [candidate("ground", latitude=23.0, longitude=77.0)]
    result = compare(
        service(candidates, records=[], open_meteo=open_meteo_client(payload)),
        now=now,
        weather_by_ground={"ground": weather_input(now)},
    )
    ground = result.grounds[0]

    assert ground.scores.metrics["weather_suitability"].value == 100
    assert ground.safety.hazardous is True
    assert ground.safety.status == "blocked"
    assert ground.recommendation.status == "not_recommended"


def test_hazardous_air_blocks_recommendation_independently():
    payload = dict(OPEN_METEO_PAYLOAD)
    payload["current"] = dict(payload["current"], us_aqi=301)
    candidates = [candidate("ground", latitude=23.0, longitude=77.0)]
    result = compare(
        service(candidates, records=[], open_meteo=open_meteo_client(payload))
    )
    ground = result.grounds[0]

    assert ground.scores.overall.status == "available"
    assert ground.safety.hazardous is True
    assert ground.safety.status == "blocked"
    assert ground.recommendation.status == "not_recommended"


def test_open_meteo_cache_reuse_avoids_repeated_upstream_calls():
    candidates = [
        candidate("a", latitude=23.0001, longitude=77.0001),
        candidate("b", latitude=23.0002, longitude=77.0002),
    ]
    calls = []
    result = compare(
        service(
            candidates,
            records=[],
            open_meteo=open_meteo_client(calls=calls),
        )
    )

    assert len(result.grounds) == 2
    assert len(calls) == 1


def test_cpcb_fetch_and_parse_are_each_performed_once(monkeypatch):
    import app.services.ground_comparison_service as comparison_module

    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(
            200,
            json={
                "count": 1,
                "records": [row("Station", "PM10", "93")],
            },
        )

    original_parse = comparison_module.parse_records

    def counting_parse(records):
        counting_parse.calls += 1
        return original_parse(records)

    counting_parse.calls = 0
    monkeypatch.setattr(comparison_module, "parse_records", counting_parse)
    instance = GroundComparisonService(
        ground_source=FakeGroundSource(
            [candidate("ground", latitude=23.0, longitude=77.0)]
        ),
        cpcb_client=make_client(handler),
        open_meteo_client=open_meteo_client(),
        settings=Settings(),
    )

    compare(instance)

    assert len(calls) == 1
    assert counting_parse.calls == 1


def test_ground_source_selector_fallback_is_preserved():
    curated = GroundSourceResult(
        candidates=[
            GroundCandidate(
                ground_id="curated:one",
                legacy_id=None,
                osm_type=None,
                osm_id=None,
                latitude=23.0,
                longitude=77.0,
                tags=GroundTags(sport="football"),
            )
        ],
        source=GroundSource(
            kind="curated",
            provider="Curated",
            retrieved_at=None,
            attribution=None,
            note="Curated",
        ),
    )
    selector = GroundSourceSelector(
        live_source=FakeGroundSource(error=OverpassTimeoutError()),
        curated_source=FakeGroundSource(result=curated),
    )
    result = compare(
        service(
            [],
            records=[],
            ground_source=selector,
        )
    )

    assert result.sources.grounds.kind == "curated"
    assert result.grounds[0].ground_id == "curated:one"
