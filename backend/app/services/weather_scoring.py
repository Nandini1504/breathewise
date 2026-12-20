"""Pure, source-neutral weather suitability scoring."""

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal

from .comparison_scoring import MetricScore
from .comparison_weights import (
    SPORT_WEATHER_HEURISTICS,
    WEATHER_HEURISTICS_VERSION,
    Sport,
    WeatherFactorHeuristics,
)


TimestampKind = Literal["observation", "forecast"]


@dataclass(frozen=True)
class WeatherInput:
    """Typed weather values supplied by a caller or future source adapter."""

    temperature_c: float | None = None
    relative_humidity_percent: float | None = None
    wind_speed: float | None = None
    wind_speed_unit: str | None = None
    precipitation: float | None = None
    precipitation_unit: str | None = None
    timestamp: datetime | None = None
    timestamp_kind: TimestampKind | None = None
    source_provenance: str | None = None


@dataclass(frozen=True)
class WeatherFreshnessLimits:
    """Provisional hackathon assumptions for weather freshness."""

    observation_max_age_minutes: float = 180.0
    observation_future_tolerance_minutes: float = 10.0
    forecast_max_past_minutes: float = 30.0
    forecast_max_future_minutes: float = 1440.0


WEATHER_FRESHNESS_ASSUMPTIONS_VERSION = (
    "1.0-provisional-hackathon-assumptions"
)
DEFAULT_WEATHER_FRESHNESS_LIMITS = WeatherFreshnessLimits()


_TEMPERATURE_LIMITS = (-100.0, 100.0)
_HUMIDITY_LIMITS = (0.0, 100.0)
_WIND_LIMITS_KMH = (0.0, 300.0)
_PRECIPITATION_LIMITS_MM = (0.0, 1000.0)


def _finite_number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def _normalized_unit(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = value.strip().lower()
    return normalized or None


def _canonical_wind(value: float, unit: str | None) -> float | None:
    normalized = _normalized_unit(unit)
    if normalized == "km/h":
        canonical = value
    elif normalized == "m/s":
        canonical = value * 3.6
    elif normalized == "mph":
        canonical = value * 1.609344
    else:
        return None
    if not _WIND_LIMITS_KMH[0] <= canonical <= _WIND_LIMITS_KMH[1]:
        return None
    return canonical


def _canonical_precipitation(value: float, unit: str | None) -> float | None:
    normalized = _normalized_unit(unit)
    if normalized == "mm":
        canonical = value
    elif normalized == "inch":
        canonical = value * 25.4
    else:
        return None
    if not _PRECIPITATION_LIMITS_MM[0] <= canonical <= _PRECIPITATION_LIMITS_MM[1]:
        return None
    return canonical


def _valid_temperature(value: object) -> float | None:
    number = _finite_number(value)
    if number is None or not _TEMPERATURE_LIMITS[0] <= number <= _TEMPERATURE_LIMITS[1]:
        return None
    return number


def _valid_humidity(value: object) -> float | None:
    number = _finite_number(value)
    if number is None or not _HUMIDITY_LIMITS[0] <= number <= _HUMIDITY_LIMITS[1]:
        return None
    return number


def _factor_score(
    value: float,
    heuristics: WeatherFactorHeuristics,
) -> float:
    if heuristics.preferred_min <= value <= heuristics.preferred_max:
        return 100.0
    if value < heuristics.preferred_min:
        span = heuristics.preferred_min - heuristics.acceptable_min
        if span <= 0:
            return 0.0
        return max(
            0.0,
            min(
                100.0,
                (value - heuristics.acceptable_min) / span * 100.0,
            ),
        )
    span = heuristics.acceptable_max - heuristics.preferred_max
    if span <= 0:
        return 0.0
    return max(
        0.0,
        min(
            100.0,
            (heuristics.acceptable_max - value) / span * 100.0,
        ),
    )


def _freshness(
    *,
    timestamp: datetime,
    timestamp_kind: TimestampKind,
    now: datetime,
    limits: WeatherFreshnessLimits,
) -> tuple[bool, float]:
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        return False, 0.0
    if now.tzinfo is None or now.utcoffset() is None:
        return False, 0.0

    timestamp_utc = timestamp.astimezone(timezone.utc)
    now_utc = now.astimezone(timezone.utc)
    age_minutes = (now_utc - timestamp_utc).total_seconds() / 60.0

    if timestamp_kind == "observation":
        valid = (
            age_minutes <= limits.observation_max_age_minutes
            and age_minutes >= -limits.observation_future_tolerance_minutes
        )
    else:
        valid = (
            age_minutes <= limits.forecast_max_past_minutes
            and age_minutes >= -limits.forecast_max_future_minutes
        )
    return valid, age_minutes


def weather_suitability_score(
    *,
    weather: WeatherInput,
    sport: Sport,
    now: datetime,
    freshness_limits: WeatherFreshnessLimits = DEFAULT_WEATHER_FRESHNESS_LIMITS,
) -> MetricScore | None:
    """Score available weather factors without renormalizing their weights."""
    heuristics = SPORT_WEATHER_HEURISTICS.get(sport)
    if heuristics is None:
        return None
    if (
        weather.timestamp is None
        or weather.timestamp_kind is None
        or weather.timestamp_kind not in ("observation", "forecast")
        or weather.source_provenance is None
        or not weather.source_provenance.strip()
    ):
        return None

    fresh, age_minutes = _freshness(
        timestamp=weather.timestamp,
        timestamp_kind=weather.timestamp_kind,
        now=now,
        limits=freshness_limits,
    )
    if not fresh:
        return None

    factor_values: dict[str, float | None] = {
        "temperature": _valid_temperature(weather.temperature_c),
        "relative_humidity": _valid_humidity(
            weather.relative_humidity_percent
        ),
    }
    wind = _finite_number(weather.wind_speed)
    factor_values["wind_speed"] = (
        _canonical_wind(wind, weather.wind_speed_unit)
        if wind is not None
        else None
    )
    precipitation = _finite_number(weather.precipitation)
    factor_values["precipitation"] = (
        _canonical_precipitation(
            precipitation,
            weather.precipitation_unit,
        )
        if precipitation is not None
        else None
    )

    supplied = {
        "temperature": weather.temperature_c,
        "relative_humidity": weather.relative_humidity_percent,
        "wind_speed": weather.wind_speed,
        "precipitation": weather.precipitation,
    }
    missing_factors: list[str] = []
    invalid_factors: list[str] = []
    invalid_reasons: dict[str, str] = {}
    for factor_name, supplied_value in supplied.items():
        if supplied_value is None:
            missing_factors.append(factor_name)
        elif factor_values[factor_name] is None:
            invalid_factors.append(factor_name)
            invalid_reasons[factor_name] = (
                "Invalid value or unit-ambiguous measurement."
            )

    factor_scores: dict[str, float] = {}
    canonical_values: dict[str, float] = {}
    canonical_units: dict[str, str] = {}
    available_weight = 0
    weighted_points = 0.0
    factor_weights = {
        name: factor.weight
        for name, factor in heuristics.as_dict().items()
    }

    for factor_name, factor in heuristics.as_dict().items():
        value = factor_values[factor_name]
        if value is None:
            continue
        score = _factor_score(value, factor)
        factor_scores[factor_name] = score
        canonical_values[factor_name] = value
        if factor_name == "wind_speed":
            canonical_units[factor_name] = "km/h"
        elif factor_name == "precipitation":
            canonical_units[factor_name] = "mm"
        elif factor_name == "temperature":
            canonical_units[factor_name] = "C"
        else:
            canonical_units[factor_name] = "%"
        available_weight += factor.weight
        weighted_points += score * factor.weight / 100.0

    if available_weight == 0:
        return None

    factor_coverage = available_weight / 100.0
    available_factors = list(factor_scores)
    return MetricScore(
        value=weighted_points,
        reason=(
            "Provisional hackathon weather suitability heuristic; "
            "not a medical safety determination or scientific validation."
        ),
        details={
            "sport": sport,
            "heuristics_version": WEATHER_HEURISTICS_VERSION,
            "freshness_assumptions_version": (
                WEATHER_FRESHNESS_ASSUMPTIONS_VERSION
            ),
            "factor_coverage": factor_coverage,
            "available_factor_weight": available_weight,
            "available_factors": available_factors,
            "missing_factors": missing_factors,
            "invalid_factors": invalid_factors,
            "invalid_factor_reasons": invalid_reasons,
            "factor_scores": factor_scores,
            "factor_weights": factor_weights,
            "canonical_values": canonical_values,
            "canonical_units": canonical_units,
            "timestamp_kind": weather.timestamp_kind,
            "source_provenance": weather.source_provenance,
            "freshness_age_minutes": age_minutes,
            "score_formula": (
                "sum(factor_score * original_factor_weight / 100); "
                "no renormalization"
            ),
        },
    )
