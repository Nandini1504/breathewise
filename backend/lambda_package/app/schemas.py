"""Response shapes of the API (these also drive the /docs page).

Design rules baked into these models:
  * `source.kind` distinguishes CPCB station measurements from Open-Meteo
    model estimates. Neither source is ever mislabeled as the other.
  * CPCB responses never calculate an AQI. An official CPCB AQI needs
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


class GroundTags(BaseModel):
    name: str | None = None
    sport: str | None = None
    leisure: str | None = None
    surface: str | None = None
    lit: str | None = None
    access: str | None = None
    fee: str | None = None
    opening_hours: str | None = None
    operator: str | None = None


class GroundQuery(BaseModel):
    latitude: float
    longitude: float
    radius_km: float
    sport: str | None = None


class GroundSource(BaseModel):
    kind: Literal["live_osm", "curated"]
    provider: str
    retrieved_at: datetime | None = None
    attribution: str | None = None
    note: str
    dataset_name: str | None = None
    dataset_version: str | None = None


class GroundResult(BaseModel):
    ground_id: str
    id: str | None = None
    osm_type: Literal["node", "way", "relation"] | None = None
    osm_id: int | None = None
    name: str | None
    latitude: float
    longitude: float
    distance_km: float
    facility_type: str | None
    sports: list[str]
    original_sports: list[str]
    tags: GroundTags


class GroundDiscoveryResponse(BaseModel):
    query: GroundQuery
    source: GroundSource
    grounds: list[GroundResult]
    count: int


class QueryInfo(BaseModel):
    latitude: float
    longitude: float
    max_distance_km: float


class SourceInfo(BaseModel):
    provider: str
    kind: Literal["station_measurement", "model_estimate"]
    resource_id: str | None = None
    retrieved_at: datetime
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
    available: bool
    value: float | None = None  # instantaneous model concentration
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


class EstimateInfo(BaseModel):
    provider: str
    valid_at: datetime
    grid_latitude: float | None = None
    grid_longitude: float | None = None
    attribution: str


class FallbackInfo(BaseModel):
    used: bool
    reason: Literal[
        "no_nearby_station",
        "no_recent_data",
        "no_data",
        "timeout_or_upstream_failure",
    ]
    cpcb_status: Literal[
        "no_station_coordinates",
        "no_station_in_range",
        "no_recent_data",
        "no_data",
    ] | None = None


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
    "model_estimate",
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
    estimate: EstimateInfo | None = None
    fallback: FallbackInfo | None = None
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
