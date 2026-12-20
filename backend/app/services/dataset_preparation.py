"""Prepare snapshot feature rows from ground, CPCB and Open-Meteo inputs.

This module does not fetch data, store history or train a model. It only
combines caller-supplied snapshot inputs into one typed row per ground.
"""

import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field

from ..schemas import GroundDiscoveryResponse, GroundTags
from .cpcb_parser import (
    CORE_POLLUTANTS,
    IST,
    POLLUTANT_LABELS,
    PollutantRecord,
    Station,
)
from .geo import haversine_km
from .open_meteo_client import OpenMeteoResult

OPEN_METEO_AIR_PROVIDER = "Open-Meteo Air Quality API"
CPCB_PROVIDER = "CPCB real-time air quality feed via data.gov.in"
WEATHER_PROVIDER = "Open-Meteo Weather API"
FUTURE_TOLERANCE_MINUTES = 10

Freshness = Literal["fresh", "stale", "expired", "unknown"]


@dataclass(frozen=True)
class CpcbSnapshot:
    """One caller-supplied CPCB snapshot."""

    stations: list[Station]
    retrieved_at: datetime
    resource_id: str | None = None
    provider: str = CPCB_PROVIDER
    source_kind: Literal["station_measurement"] = "station_measurement"


@dataclass(frozen=True)
class OpenMeteoWeatherInput:
    """One caller-supplied Open-Meteo weather estimate."""

    values: dict[str, float | None]
    units: dict[str, str | None]
    valid_at: datetime
    retrieved_at: datetime
    grid_latitude: float | None = None
    grid_longitude: float | None = None
    provider: str = WEATHER_PROVIDER
    attribution: str = "Open-Meteo.com Weather API"
    source_kind: Literal["model_estimate"] = "model_estimate"


@dataclass(frozen=True)
class DatasetPreparationInput:
    """Inputs for producing one feature row per ground."""

    grounds: GroundDiscoveryResponse
    cpcb_snapshot: CpcbSnapshot
    feature_timestamp: datetime
    prepared_at: datetime
    open_meteo_air_by_ground: dict[str, OpenMeteoResult] = field(
        default_factory=dict
    )
    weather_by_ground: dict[str, OpenMeteoWeatherInput] | None = None
    stale_after_minutes: int = 180
    max_age_minutes: int = 1440


class CpcbPollutantFeatures(BaseModel):
    label: str
    available: bool
    average: float | None = None
    minimum: float | None = None
    maximum: float | None = None
    unit: str | None = None
    observed_at: datetime | None = None
    age_minutes: int | None = None
    freshness: Freshness
    quality_flags: list[str] = Field(default_factory=list)


class OpenMeteoPollutantFeatures(BaseModel):
    label: str
    available: bool
    value: float | None = None
    unit: str | None = None


class DatasetFeatureRow(BaseModel):
    """One ML-ready snapshot row."""

    schema_version: str
    feature_timestamp_utc: datetime
    feature_timestamp_ist: datetime
    prepared_at: datetime

    ground_id: str
    ground_latitude: float
    ground_longitude: float
    ground_name: str | None = None
    ground_facility_type: str | None = None
    ground_sports: list[str] = Field(default_factory=list)
    ground_original_sports: list[str] = Field(default_factory=list)
    ground_tags: GroundTags
    ground_source_kind: Literal["live_osm", "curated"]
    ground_source_provider: str
    ground_source_retrieved_at: datetime | None = None

    utc_year: int
    utc_month: int
    utc_day: int
    utc_hour: int
    utc_minute: int
    utc_day_of_week: int
    utc_day_of_year: int
    utc_is_weekend: bool
    utc_hour_sin: float
    utc_hour_cos: float
    utc_day_of_week_sin: float
    utc_day_of_week_cos: float
    utc_month_sin: float
    utc_month_cos: float

    ist_year: int
    ist_month: int
    ist_day: int
    ist_hour: int
    ist_minute: int
    ist_day_of_week: int
    ist_day_of_year: int
    ist_is_weekend: bool
    ist_hour_sin: float
    ist_hour_cos: float
    ist_day_of_week_sin: float
    ist_day_of_week_cos: float
    ist_month_sin: float
    ist_month_cos: float

    cpcb_source_kind: Literal["station_measurement"]
    cpcb_source_provider: str
    cpcb_resource_id: str | None = None
    cpcb_retrieved_at: datetime
    cpcb_retrieval_age_minutes: int | None = None
    cpcb_retrieval_freshness: Freshness

    cpcb_station_name: str | None = None
    cpcb_station_city: str | None = None
    cpcb_station_state: str | None = None
    cpcb_station_latitude: float | None = None
    cpcb_station_longitude: float | None = None
    cpcb_station_to_ground_distance_km: float | None = None
    cpcb_pollutants: dict[str, CpcbPollutantFeatures]

    open_meteo_air_source_kind: Literal["model_estimate"] | None = None
    open_meteo_air_provider: str | None = None
    open_meteo_air_attribution: str | None = None
    open_meteo_air_valid_at: datetime | None = None
    open_meteo_air_retrieved_at: datetime | None = None
    open_meteo_air_grid_latitude: float | None = None
    open_meteo_air_grid_longitude: float | None = None
    open_meteo_air_valid_age_minutes: int | None = None
    open_meteo_air_valid_freshness: Freshness
    open_meteo_air_retrieval_age_minutes: int | None = None
    open_meteo_air_retrieval_freshness: Freshness
    open_meteo_air_pollutants: dict[str, OpenMeteoPollutantFeatures]

    weather_source_kind: Literal["model_estimate"] | None = None
    weather_provider: str | None = None
    weather_attribution: str | None = None
    weather_valid_at: datetime | None = None
    weather_retrieved_at: datetime | None = None
    weather_grid_latitude: float | None = None
    weather_grid_longitude: float | None = None
    weather_valid_age_minutes: int | None = None
    weather_valid_freshness: Freshness
    weather_retrieval_age_minutes: int | None = None
    weather_retrieval_freshness: Freshness
    weather_temperature_2m: float | None = None
    weather_temperature_2m_unit: str | None = None
    weather_relative_humidity_2m: float | None = None
    weather_relative_humidity_2m_unit: str | None = None
    weather_wind_speed_10m: float | None = None
    weather_wind_speed_10m_unit: str | None = None
    weather_precipitation: float | None = None
    weather_precipitation_unit: str | None = None

    target_timestamp: datetime | None = None
    target_pm2_5: float | None = None
    target_pm10: float | None = None
    target_source: str | None = None


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _cyclic(value: int, period: int) -> tuple[float, float]:
    angle = 2 * math.pi * value / period
    return math.sin(angle), math.cos(angle)


def _timestamp_features(value: datetime) -> dict[str, object]:
    utc = _as_utc(value)
    ist = utc.astimezone(IST)
    hour_sin, hour_cos = _cyclic(utc.hour, 24)
    day_sin, day_cos = _cyclic(utc.weekday(), 7)
    month_sin, month_cos = _cyclic(utc.month - 1, 12)
    ist_hour_sin, ist_hour_cos = _cyclic(ist.hour, 24)
    ist_day_sin, ist_day_cos = _cyclic(ist.weekday(), 7)
    ist_month_sin, ist_month_cos = _cyclic(ist.month - 1, 12)

    return {
        "feature_timestamp_utc": utc,
        "feature_timestamp_ist": ist,
        "utc_year": utc.year,
        "utc_month": utc.month,
        "utc_day": utc.day,
        "utc_hour": utc.hour,
        "utc_minute": utc.minute,
        "utc_day_of_week": utc.weekday(),
        "utc_day_of_year": utc.timetuple().tm_yday,
        "utc_is_weekend": utc.weekday() >= 5,
        "utc_hour_sin": hour_sin,
        "utc_hour_cos": hour_cos,
        "utc_day_of_week_sin": day_sin,
        "utc_day_of_week_cos": day_cos,
        "utc_month_sin": month_sin,
        "utc_month_cos": month_cos,
        "ist_year": ist.year,
        "ist_month": ist.month,
        "ist_day": ist.day,
        "ist_hour": ist.hour,
        "ist_minute": ist.minute,
        "ist_day_of_week": ist.weekday(),
        "ist_day_of_year": ist.timetuple().tm_yday,
        "ist_is_weekend": ist.weekday() >= 5,
        "ist_hour_sin": ist_hour_sin,
        "ist_hour_cos": ist_hour_cos,
        "ist_day_of_week_sin": ist_day_sin,
        "ist_day_of_week_cos": ist_day_cos,
        "ist_month_sin": ist_month_sin,
        "ist_month_cos": ist_month_cos,
    }


def _age_and_freshness(
    observed_at: datetime | None,
    reference_at: datetime,
    *,
    stale_after_minutes: int,
    max_age_minutes: int,
) -> tuple[int | None, Freshness]:
    if observed_at is None:
        return None, "unknown"

    minutes = (_as_utc(reference_at) - _as_utc(observed_at)).total_seconds() / 60
    if minutes < -FUTURE_TOLERANCE_MINUTES:
        return None, "unknown"

    age = max(0, int(minutes))
    if age > max_age_minutes:
        return age, "expired"
    if age > stale_after_minutes:
        return age, "stale"
    return age, "fresh"


def _valid_coordinates(station: Station) -> tuple[float, float] | None:
    latitude = station.latitude
    longitude = station.longitude
    if (
        isinstance(latitude, bool)
        or isinstance(longitude, bool)
        or latitude is None
        or longitude is None
        or not math.isfinite(latitude)
        or not math.isfinite(longitude)
        or not (-90 <= latitude <= 90)
        or not (-180 <= longitude <= 180)
    ):
        return None
    return latitude, longitude


def _nearest_station(
    stations: list[Station],
    ground_latitude: float,
    ground_longitude: float,
) -> tuple[Station, float] | None:
    if not (
        math.isfinite(ground_latitude)
        and math.isfinite(ground_longitude)
        and -90 <= ground_latitude <= 90
        and -180 <= ground_longitude <= 180
    ):
        return None

    candidates: list[tuple[float, Station]] = []
    for station in stations:
        coordinates = _valid_coordinates(station)
        if coordinates is None:
            continue
        station_latitude, station_longitude = coordinates
        distance = haversine_km(
            ground_latitude,
            ground_longitude,
            station_latitude,
            station_longitude,
        )
        candidates.append((distance, station))

    if not candidates:
        return None
    distance, station = min(candidates, key=lambda candidate: candidate[0])
    return station, distance


def _cpcb_pollutants(
    station: Station | None,
    feature_timestamp: datetime,
    *,
    stale_after_minutes: int,
    max_age_minutes: int,
) -> dict[str, CpcbPollutantFeatures]:
    pollutants: dict[str, CpcbPollutantFeatures] = {}
    for key in CORE_POLLUTANTS:
        record: PollutantRecord | None = (
            station.pollutants.get(key) if station is not None else None
        )
        if record is None:
            pollutants[key] = CpcbPollutantFeatures(
                label=POLLUTANT_LABELS[key],
                available=False,
                freshness="unknown",
            )
            continue

        age, freshness = _age_and_freshness(
            record.observed_at,
            feature_timestamp,
            stale_after_minutes=stale_after_minutes,
            max_age_minutes=max_age_minutes,
        )
        pollutants[key] = CpcbPollutantFeatures(
            label=record.label,
            available=record.average is not None,
            average=record.average,
            minimum=record.minimum,
            maximum=record.maximum,
            unit=record.unit,
            observed_at=record.observed_at,
            age_minutes=age,
            freshness=freshness,
            quality_flags=record.quality_flags(),
        )
    return pollutants


def _open_meteo_pollutants(
    result: OpenMeteoResult | None,
) -> dict[str, OpenMeteoPollutantFeatures]:
    pollutants: dict[str, OpenMeteoPollutantFeatures] = {}
    for key in CORE_POLLUTANTS:
        value = result.values.get(key) if result is not None else None
        unit = result.units.get(key) if result is not None else None
        pollutants[key] = OpenMeteoPollutantFeatures(
            label=POLLUTANT_LABELS[key],
            available=value is not None,
            value=value,
            unit=unit,
        )
    return pollutants


def _weather_values(
    weather: OpenMeteoWeatherInput | None,
) -> dict[str, object]:
    values = weather.values if weather is not None else {}
    units = weather.units if weather is not None else {}
    return {
        "weather_temperature_2m": values.get("temperature_2m"),
        "weather_temperature_2m_unit": units.get("temperature_2m"),
        "weather_relative_humidity_2m": values.get("relative_humidity_2m"),
        "weather_relative_humidity_2m_unit": units.get(
            "relative_humidity_2m"
        ),
        "weather_wind_speed_10m": values.get("wind_speed_10m"),
        "weather_wind_speed_10m_unit": units.get("wind_speed_10m"),
        "weather_precipitation": values.get("precipitation"),
        "weather_precipitation_unit": units.get("precipitation"),
    }


def prepare_dataset_rows(
    input_data: DatasetPreparationInput,
) -> list[DatasetFeatureRow]:
    """Produce one feature row per ground without fetching or storing data."""

    feature_timestamp = _as_utc(input_data.feature_timestamp)
    prepared_at = _as_utc(input_data.prepared_at)
    timestamp_features = _timestamp_features(feature_timestamp)

    cpcb_retrieval_age, cpcb_retrieval_freshness = _age_and_freshness(
        input_data.cpcb_snapshot.retrieved_at,
        feature_timestamp,
        stale_after_minutes=input_data.stale_after_minutes,
        max_age_minutes=input_data.max_age_minutes,
    )

    rows: list[DatasetFeatureRow] = []
    for ground in input_data.grounds.grounds:
        nearest = _nearest_station(
            input_data.cpcb_snapshot.stations,
            ground.latitude,
            ground.longitude,
        )
        station = nearest[0] if nearest is not None else None
        distance = nearest[1] if nearest is not None else None

        air = input_data.open_meteo_air_by_ground.get(ground.ground_id)
        weather = (
            input_data.weather_by_ground.get(ground.ground_id)
            if input_data.weather_by_ground is not None
            else None
        )

        air_valid_age, air_valid_freshness = _age_and_freshness(
            air.valid_at if air is not None else None,
            feature_timestamp,
            stale_after_minutes=input_data.stale_after_minutes,
            max_age_minutes=input_data.max_age_minutes,
        )
        air_retrieval_age, air_retrieval_freshness = _age_and_freshness(
            air.retrieved_at if air is not None else None,
            feature_timestamp,
            stale_after_minutes=input_data.stale_after_minutes,
            max_age_minutes=input_data.max_age_minutes,
        )
        weather_valid_age, weather_valid_freshness = _age_and_freshness(
            weather.valid_at if weather is not None else None,
            feature_timestamp,
            stale_after_minutes=input_data.stale_after_minutes,
            max_age_minutes=input_data.max_age_minutes,
        )
        weather_retrieval_age, weather_retrieval_freshness = _age_and_freshness(
            weather.retrieved_at if weather is not None else None,
            feature_timestamp,
            stale_after_minutes=input_data.stale_after_minutes,
            max_age_minutes=input_data.max_age_minutes,
        )

        rows.append(
            DatasetFeatureRow(
                schema_version="1",
                prepared_at=prepared_at,
                **timestamp_features,
                ground_id=ground.ground_id,
                ground_latitude=ground.latitude,
                ground_longitude=ground.longitude,
                ground_name=ground.name,
                ground_facility_type=ground.facility_type,
                ground_sports=ground.sports,
                ground_original_sports=ground.original_sports,
                ground_tags=ground.tags,
                ground_source_kind=input_data.grounds.source.kind,
                ground_source_provider=input_data.grounds.source.provider,
                ground_source_retrieved_at=input_data.grounds.source.retrieved_at,
                cpcb_source_kind=input_data.cpcb_snapshot.source_kind,
                cpcb_source_provider=input_data.cpcb_snapshot.provider,
                cpcb_resource_id=input_data.cpcb_snapshot.resource_id,
                cpcb_retrieved_at=input_data.cpcb_snapshot.retrieved_at,
                cpcb_retrieval_age_minutes=cpcb_retrieval_age,
                cpcb_retrieval_freshness=cpcb_retrieval_freshness,
                cpcb_station_name=station.name if station is not None else None,
                cpcb_station_city=station.city if station is not None else None,
                cpcb_station_state=station.state if station is not None else None,
                cpcb_station_latitude=(
                    station.latitude if station is not None else None
                ),
                cpcb_station_longitude=(
                    station.longitude if station is not None else None
                ),
                cpcb_station_to_ground_distance_km=distance,
                cpcb_pollutants=_cpcb_pollutants(
                    station,
                    feature_timestamp,
                    stale_after_minutes=input_data.stale_after_minutes,
                    max_age_minutes=input_data.max_age_minutes,
                ),
                open_meteo_air_source_kind=(
                    "model_estimate" if air is not None else None
                ),
                open_meteo_air_provider=(
                    OPEN_METEO_AIR_PROVIDER if air is not None else None
                ),
                open_meteo_air_attribution=(
                    air.attribution if air is not None else None
                ),
                open_meteo_air_valid_at=air.valid_at if air is not None else None,
                open_meteo_air_retrieved_at=(
                    air.retrieved_at if air is not None else None
                ),
                open_meteo_air_grid_latitude=(
                    air.grid_latitude if air is not None else None
                ),
                open_meteo_air_grid_longitude=(
                    air.grid_longitude if air is not None else None
                ),
                open_meteo_air_valid_age_minutes=air_valid_age,
                open_meteo_air_valid_freshness=air_valid_freshness,
                open_meteo_air_retrieval_age_minutes=air_retrieval_age,
                open_meteo_air_retrieval_freshness=air_retrieval_freshness,
                open_meteo_air_pollutants=_open_meteo_pollutants(air),
                weather_source_kind=(
                    weather.source_kind if weather is not None else None
                ),
                weather_provider=(
                    weather.provider if weather is not None else None
                ),
                weather_attribution=(
                    weather.attribution if weather is not None else None
                ),
                weather_valid_at=weather.valid_at if weather is not None else None,
                weather_retrieved_at=(
                    weather.retrieved_at if weather is not None else None
                ),
                weather_grid_latitude=(
                    weather.grid_latitude if weather is not None else None
                ),
                weather_grid_longitude=(
                    weather.grid_longitude if weather is not None else None
                ),
                weather_valid_age_minutes=weather_valid_age,
                weather_valid_freshness=weather_valid_freshness,
                weather_retrieval_age_minutes=weather_retrieval_age,
                weather_retrieval_freshness=weather_retrieval_freshness,
                **_weather_values(weather),
            )
        )

    return rows
