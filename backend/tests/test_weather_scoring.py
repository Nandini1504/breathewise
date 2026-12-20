"""Tests for the pure, source-neutral weather suitability scorer."""

from datetime import datetime, timedelta, timezone

import pytest

from app.services.comparison_weights import (
    SPORT_WEATHER_HEURISTICS,
    SUPPORTED_SPORTS,
    WEATHER_HEURISTICS_VERSION,
)
from app.services.weather_scoring import (
    DEFAULT_WEATHER_FRESHNESS_LIMITS,
    WEATHER_FRESHNESS_ASSUMPTIONS_VERSION,
    WeatherFreshnessLimits,
    WeatherInput,
    weather_suitability_score,
)


NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)


def weather(**overrides) -> WeatherInput:
    values = {
        "temperature_c": 20.0,
        "relative_humidity_percent": 50.0,
        "wind_speed": 10.0,
        "wind_speed_unit": "km/h",
        "precipitation": 0.0,
        "precipitation_unit": "mm",
        "timestamp": NOW,
        "timestamp_kind": "observation",
        "source_provenance": "Test weather source",
    }
    values.update(overrides)
    return WeatherInput(**values)


def score(input_data, *, sport="football", now=NOW, limits=None):
    return weather_suitability_score(
        weather=input_data,
        sport=sport,
        now=now,
        freshness_limits=limits or DEFAULT_WEATHER_FRESHNESS_LIMITS,
    )


def test_sport_weather_config_is_versioned_distinct_and_sums_to_100():
    assert WEATHER_HEURISTICS_VERSION.startswith("1.0")
    assert len(SPORT_WEATHER_HEURISTICS) == len(SUPPORTED_SPORTS)
    assert len(
        {
            tuple(factor.weight for factor in heuristics.as_dict().values())
            for heuristics in SPORT_WEATHER_HEURISTICS.values()
        }
    ) > 1
    for heuristics in SPORT_WEATHER_HEURISTICS.values():
        assert sum(
            factor.weight for factor in heuristics.as_dict().values()
        ) == 100


@pytest.mark.parametrize(
    "sport",
    ["football", "cricket", "tennis", "basketball", "running", "swimming"],
)
def test_all_six_sports_receive_a_weather_score(sport):
    input_data = weather(
        temperature_c={
            "football": 20,
            "cricket": 25,
            "tennis": 22,
            "basketball": 24,
            "running": 18,
            "swimming": 26,
        }[sport],
        relative_humidity_percent={
            "football": 50,
            "cricket": 60,
            "tennis": 50,
            "basketball": 60,
            "running": 50,
            "swimming": 60,
        }[sport],
    )

    result = score(input_data, sport=sport)

    assert result is not None
    assert result.value == 100
    assert result.details["factor_coverage"] == 1
    assert result.details["available_factors"] == [
        "temperature",
        "relative_humidity",
        "wind_speed",
        "precipitation",
    ]


def test_partial_score_uses_original_weights_without_renormalization():
    result = score(
        weather(
            wind_speed=None,
            wind_speed_unit=None,
            precipitation=None,
            precipitation_unit=None,
        )
    )

    assert result is not None
    assert result.value == 50
    assert result.details["factor_coverage"] == 0.5
    assert result.details["available_factor_weight"] == 50
    assert result.details["missing_factors"] == [
        "wind_speed",
        "precipitation",
    ]
    assert result.details["available_factors"] == [
        "temperature",
        "relative_humidity",
    ]


def test_invalid_supplied_factor_is_listed_and_excluded():
    result = score(
        weather(
            wind_speed=10,
            wind_speed_unit="unknown",
            precipitation=None,
            precipitation_unit=None,
        )
    )

    assert result is not None
    assert result.value == 50
    assert result.details["factor_coverage"] == 0.5
    assert result.details["invalid_factors"] == ["wind_speed"]
    assert result.details["missing_factors"] == ["precipitation"]
    assert result.details["invalid_factor_reasons"]["wind_speed"]


def test_all_missing_factors_returns_unavailable():
    result = score(
        weather(
            temperature_c=None,
            relative_humidity_percent=None,
            wind_speed=None,
            wind_speed_unit=None,
            precipitation=None,
            precipitation_unit=None,
        )
    )

    assert result is None


@pytest.mark.parametrize(
    "input_data",
    [
        weather(temperature_c=float("nan")),
        weather(temperature_c=101),
        weather(relative_humidity_percent=101),
        weather(wind_speed=-1),
        weather(precipitation=-1),
        weather(wind_speed_unit="unknown"),
        weather(precipitation_unit="unknown"),
    ],
)
def test_invalid_values_are_not_scored(input_data):
    result = score(input_data)

    assert result is not None
    assert result.details["invalid_factors"]
    assert result.details["factor_coverage"] < 1


def test_missing_timestamp_kind_or_provenance_returns_unavailable():
    assert score(weather(timestamp=None)) is None
    assert score(weather(timestamp_kind=None)) is None
    assert score(weather(source_provenance=None)) is None
    assert score(weather(source_provenance=" ")) is None


def test_naive_timestamp_returns_unavailable():
    assert score(
        weather(timestamp=datetime(2026, 12, 20, 12, 0))
    ) is None


def test_observation_staleness_is_configurable():
    stale = weather(timestamp=NOW - timedelta(minutes=181))
    assert score(stale) is None

    custom_limits = WeatherFreshnessLimits(
        observation_max_age_minutes=240,
        observation_future_tolerance_minutes=10,
        forecast_max_past_minutes=30,
        forecast_max_future_minutes=1440,
    )
    assert score(stale, limits=custom_limits) is not None


def test_observation_future_timestamp_tolerance_is_applied():
    assert score(weather(timestamp=NOW + timedelta(minutes=11))) is None
    assert score(weather(timestamp=NOW + timedelta(minutes=9))) is not None


def test_forecast_freshness_limits_are_applied():
    forecast = weather(
        timestamp=NOW + timedelta(hours=2),
        timestamp_kind="forecast",
    )
    assert score(forecast) is not None
    assert score(
        weather(
            timestamp=NOW + timedelta(hours=25),
            timestamp_kind="forecast",
        )
    ) is None
    assert score(
        weather(
            timestamp=NOW - timedelta(minutes=31),
            timestamp_kind="forecast",
        )
    ) is None


def test_wind_unit_conversions_produce_canonical_values():
    kmh = score(weather(wind_speed=36, wind_speed_unit="km/h"))
    ms = score(weather(wind_speed=10, wind_speed_unit="m/s"))
    mph = score(weather(wind_speed=22.36936, wind_speed_unit="mph"))

    assert kmh is not None
    assert ms is not None
    assert mph is not None
    assert kmh.details["canonical_values"]["wind_speed"] == pytest.approx(36)
    assert ms.details["canonical_values"]["wind_speed"] == pytest.approx(36)
    assert mph.details["canonical_values"]["wind_speed"] == pytest.approx(36)
    assert kmh.details["canonical_units"]["wind_speed"] == "km/h"


def test_precipitation_unit_conversions_produce_canonical_values():
    mm = score(weather(precipitation=25.4, precipitation_unit="mm"))
    inch = score(weather(precipitation=1, precipitation_unit="inch"))

    assert mm is not None
    assert inch is not None
    assert mm.details["canonical_values"]["precipitation"] == pytest.approx(25.4)
    assert inch.details["canonical_values"]["precipitation"] == pytest.approx(25.4)
    assert inch.details["canonical_units"]["precipitation"] == "mm"


def test_provisional_versions_and_reason_are_visible():
    result = score(weather())

    assert result is not None
    assert result.details["heuristics_version"] == WEATHER_HEURISTICS_VERSION
    assert (
        result.details["freshness_assumptions_version"]
        == WEATHER_FRESHNESS_ASSUMPTIONS_VERSION
    )
    assert "Provisional hackathon" in result.reason
    assert "medical safety" in result.reason
