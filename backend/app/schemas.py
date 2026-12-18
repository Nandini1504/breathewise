"""Response shapes of the API (these also drive the /docs page).

Design rules baked into these models:
  * `source.kind` can only be "station_measurement". This backend never mixes
    in Open-Meteo model estimates, and never labels anything as CPCB unless it
    came from the CPCB feed.
  * `aqi` is always "not available" for now. An official CPCB AQI needs
    24-hour (8-hour for CO and O3) averages, and one snapshot cannot give that.
  * Missing values are `null`, never 0.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    status: Literal["ok"]
    service: str
    version: str
    # Only whether a key is set. The key itself is never exposed.
    cpcb_api_key_configured: bool


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorDetail


class QueryInfo(BaseModel):
    latitude: float
    longitude: float
    max_distance_km: float


class SourceInfo(BaseModel):
    provider: str
    # Only measured station data is ever returned by this backend.
    kind: Literal["station_measurement"]
    resource_id: str
    retrieved_at: datetime  # when *we* fetched it from data.gov.in
    note: str


class StationInfo(BaseModel):
    name: str
    city: str | None = None
    state: str | None = None
    latitude: float
    longitude: float
    distance_km: float


class PollutantReading(BaseModel):
    label: str
    available: bool  # True only when a usable numeric average exists
    average: float | None = None
    minimum: float | None = None
    maximum: float | None = None
    unit: str | None = None  # null when the feed gives no unit (live rows have none)
    observed_at: datetime | None = None
    age_minutes: int | None = None
    is_stale: bool | None = None  # null when the age cannot be determined
    quality_flags: list[str] = Field(default_factory=list)
    note: str | None = None  # why a value is missing / excluded


class AqiInfo(BaseModel):
    available: bool
    value: int | None = None
    standard: str
    reason: str


class CoverageInfo(BaseModel):
    records_fetched: int
    pages_fetched: int
    records_total_reported: int | None = None
    possibly_truncated: bool
    stations_in_feed: int
    stations_with_coordinates: int
    nearest_station_distance_km: float | None = None
    note: str


AirStatus = Literal[
    "ok",
    "no_data",
    "no_station_coordinates",
    "no_station_in_range",
    "no_recent_data",
]


class AirCurrentResponse(BaseModel):
    status: AirStatus
    message: str
    query: QueryInfo
    source: SourceInfo
    station: StationInfo | None = None
    observed_at: datetime | None = None
    age_minutes: int | None = None
    is_stale: bool | None = None
    # Keys match the frontend's pollutantInfo keys: pm2_5, pm10, carbon_monoxide,
    # nitrogen_dioxide, sulphur_dioxide, ozone (plus extras such as ammonia
    # only if the feed provides them).
    pollutants: dict[str, PollutantReading] = Field(default_factory=dict)
    aqi: AqiInfo
    coverage: CoverageInfo
    warnings: list[str] = Field(default_factory=list)
