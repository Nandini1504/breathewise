"""Business logic for GET /air/current.

Flow:
  1. download (or reuse cached) CPCB records        -> cpcb_client.py
  2. clean them into stations + pollutant readings  -> cpcb_parser.py
  3. find the nearest station with usable data      -> this file
  4. describe the result honestly                   -> this file

Hard rules enforced here:
  * We never invent values. Missing stays missing (null).
  * We do NOT compute an AQI. An official CPCB AQI needs 24-hour averages
    (8-hour for CO and O3); a single snapshot cannot provide that.
  * Only CPCB station data is returned. Model estimates (e.g. Open-Meteo)
    are not mixed in, so nothing can be mislabelled as a CPCB measurement.
"""

from datetime import datetime, timezone

from ..config import Settings
from ..errors import (
    UpstreamBadResponseError,
    UpstreamError,
    UpstreamRateLimitError,
    UpstreamTimeoutError,
)
from ..schemas import (
    AirCurrentResponse,
    AqiInfo,
    CoverageInfo,
    EstimateInfo,
    FallbackInfo,
    PollutantReading,
    QueryInfo,
    SourceInfo,
    StationInfo,
)
from .cpcb_client import CpcbClient, RawFetchResult
from .cpcb_parser import (
    CORE_POLLUTANTS,
    POLLUTANT_LABELS,
    ParseResult,
    PollutantRecord,
    Station,
    parse_records,
)
from .geo import haversine_km
from .open_meteo_client import (
    OpenMeteoClient,
    OpenMeteoResult,
    OpenMeteoUnavailableError,
)

# A timestamp more than this far in the future is not trusted.
_FUTURE_TOLERANCE_MINUTES = 10

COVERAGE_NOTE = (
    "Based only on the records data.gov.in returned for this request. "
    "Complete Pan-India station coverage has NOT been verified."
)

AQI_REASON = (
    "No AQI is calculated. An official CPCB AQI needs 24-hour averages "
    "(8-hour for CO and O3) and a minimum number of pollutants; this endpoint "
    "returns a single snapshot of pollutant values."
)

STATUS_MESSAGES = {
    "ok": "Showing the nearest CPCB station with usable pollutant readings.",
    "model_estimate": (
        "Showing an Open-Meteo model estimate because usable CPCB station "
        "data was unavailable."
    ),
    "no_data": "data.gov.in returned no usable station rows.",
    "no_station_coordinates": (
        "Stations were returned, but none has coordinates, so the nearest "
        "station cannot be determined."
    ),
    "no_station_in_range": "No CPCB station with coordinates was found within the search distance.",
    "no_recent_data": (
        "Stations were found within range, but none has a recent usable "
        "pollutant reading."
    ),
}


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

def age_in_minutes(observed_at: datetime | None, now: datetime) -> int | None:
    """Minutes since `observed_at`, or None if unknown / untrustworthy."""
    if observed_at is None:
        return None
    minutes = (now - observed_at).total_seconds() / 60
    if minutes < -_FUTURE_TOLERANCE_MINUTES:
        return None  # a timestamp from the future is a data fault
    return max(0, int(minutes))


def _build_reading(
    label: str,
    record: PollutantRecord | None,
    now: datetime,
    settings: Settings,
) -> PollutantReading:
    """Describe one pollutant, including *why* a value may be missing."""
    if record is None:
        return PollutantReading(
            label=label, available=False, note="Not reported by this station."
        )

    age = age_in_minutes(record.observed_at, now)
    common = dict(
        label=label,
        unit=record.unit,
        observed_at=record.observed_at,
        age_minutes=age,
        quality_flags=record.quality_flags(),
    )

    # Too old to trust: drop the numbers entirely.
    if age is not None and age > settings.max_age_minutes:
        hours = settings.max_age_minutes // 60
        return PollutantReading(
            **common,
            available=False,
            is_stale=True,
            note=f"Reading is older than {hours} hours and was excluded.",
        )

    is_stale = (age > settings.stale_after_minutes) if age is not None else None

    if record.average is None:
        return PollutantReading(
            **common,
            minimum=record.minimum,
            maximum=record.maximum,
            available=False,
            is_stale=is_stale,
            note="No numeric average was reported.",
        )

    return PollutantReading(
        **common,
        average=record.average,
        minimum=record.minimum,
        maximum=record.maximum,
        available=True,
        is_stale=is_stale,
    )


def _build_readings(
    station: Station, now: datetime, settings: Settings
) -> dict[str, PollutantReading]:
    """Readings for the six core pollutants (always) plus any extras."""
    readings = {
        key: _build_reading(POLLUTANT_LABELS[key], station.pollutants.get(key), now, settings)
        for key in CORE_POLLUTANTS
    }
    for key, record in station.pollutants.items():
        if key not in readings:  # e.g. ammonia, if the feed has it
            readings[key] = _build_reading(record.label, record, now, settings)
    return readings


def _feed_warnings(fetch: RawFetchResult, parsed: ParseResult) -> list[str]:
    """Warnings about the download as a whole."""
    warnings = []
    if fetch.possibly_truncated:
        warnings.append(
            "Not every record could be downloaded (page limit reached or fewer "
            "records than the dataset's reported total). Some stations may be missing."
        )
    if parsed.rows_skipped:
        warnings.append(f"{parsed.rows_skipped} unusable row(s) in the feed were skipped.")
    if parsed.unrecognised_pollutant_ids:
        ids = ", ".join(sorted(parsed.unrecognised_pollutant_ids))
        warnings.append(f"Ignored pollutant ids this backend does not recognise: {ids}.")
    return warnings


def _empty_cpcb_coverage() -> CoverageInfo:
    return CoverageInfo(
        records_fetched=0,
        pages_fetched=0,
        records_total_reported=None,
        possibly_truncated=False,
        stations_in_feed=0,
        stations_with_coordinates=0,
        nearest_station_distance_km=None,
        note="CPCB coverage is unavailable because the upstream request failed.",
    )


def _model_readings(result: OpenMeteoResult) -> dict[str, PollutantReading]:
    readings = {}
    for key in CORE_POLLUTANTS:
        value = result.values.get(key)
        available = value is not None
        readings[key] = PollutantReading(
            label=POLLUTANT_LABELS[key],
            available=available,
            value=value,
            unit=result.units.get(key),
            note=(
                "Open-Meteo model estimate."
                if available
                else "Open-Meteo did not report a usable value."
            ),
        )
    return readings


async def _open_meteo_response(
    *,
    open_meteo_client: OpenMeteoClient,
    latitude: float,
    longitude: float,
    query: QueryInfo,
    reason: str,
    cpcb_status: str | None,
    coverage: CoverageInfo,
    warnings: list[str],
) -> AirCurrentResponse | None:
    try:
        result = await open_meteo_client.get_estimate(latitude, longitude)
    except OpenMeteoUnavailableError:
        return None

    model_warnings = list(warnings)
    model_warnings.append(
        "CPCB station data was unavailable; these are Open-Meteo model estimates."
    )
    aqi_available = result.us_aqi is not None
    return AirCurrentResponse(
        status="model_estimate",
        message=STATUS_MESSAGES["model_estimate"],
        query=query,
        source=SourceInfo(
            provider="Open-Meteo Air Quality API",
            kind="model_estimate",
            resource_id=None,
            retrieved_at=result.retrieved_at,
            note="Model-derived estimate, not a CPCB station measurement.",
        ),
        estimate=EstimateInfo(
            provider="Open-Meteo",
            valid_at=result.valid_at,
            grid_latitude=result.grid_latitude,
            grid_longitude=result.grid_longitude,
            attribution=result.attribution,
        ),
        fallback=FallbackInfo(
            used=True,
            reason=reason,
            cpcb_status=cpcb_status,
        ),
        station=None,
        observed_at=None,
        age_minutes=None,
        is_stale=None,
        pollutants=_model_readings(result),
        aqi=AqiInfo(
            available=aqi_available,
            value=result.us_aqi,
            standard="US AQI",
            reason=(
                "Open-Meteo supplied US AQI. It is a model estimate and is "
                "not CPCB NAQI."
                if aqi_available
                else "Open-Meteo did not supply a usable US AQI value."
            ),
        ),
        coverage=coverage,
        warnings=model_warnings,
    )


# --------------------------------------------------------------------------
# Main entry point
# --------------------------------------------------------------------------

async def get_current_air(
    *,
    client: CpcbClient,
    open_meteo_client: OpenMeteoClient,
    settings: Settings,
    latitude: float,
    longitude: float,
    max_distance_km: float,
    now: datetime | None = None,
) -> AirCurrentResponse:
    """Find the nearest CPCB station, falling back to Open-Meteo when needed."""
    now = now or datetime.now(timezone.utc)
    query = QueryInfo(
        latitude=latitude, longitude=longitude, max_distance_km=max_distance_km
    )

    try:
        fetch = await client.get_records()
    except (
        UpstreamTimeoutError,
        UpstreamError,
        UpstreamBadResponseError,
        UpstreamRateLimitError,
    ) as cpcb_error:
        if settings.open_meteo_fallback_enabled:
            model = await _open_meteo_response(
                open_meteo_client=open_meteo_client,
                latitude=latitude,
                longitude=longitude,
                query=query,
                reason="timeout_or_upstream_failure",
                cpcb_status=None,
                coverage=_empty_cpcb_coverage(),
                warnings=[],
            )
            if model is not None:
                return model
        raise cpcb_error from None

    parsed = parse_records(fetch.records)
    warnings = _feed_warnings(fetch, parsed)

    # Distance to every station that has coordinates, nearest first.
    located = sorted(
        (
            (haversine_km(latitude, longitude, s.latitude, s.longitude), s)
            for s in parsed.stations
            if s.has_coordinates
        ),
        key=lambda pair: pair[0],
    )

    coverage = CoverageInfo(
        records_fetched=len(fetch.records),
        pages_fetched=fetch.pages_fetched,
        records_total_reported=fetch.total_reported,
        possibly_truncated=fetch.possibly_truncated,
        stations_in_feed=len(parsed.stations),
        stations_with_coordinates=len(located),
        nearest_station_distance_km=round(located[0][0], 1) if located else None,
        note=COVERAGE_NOTE,
    )
    source = SourceInfo(
        provider="CPCB real-time air quality feed via data.gov.in",
        kind="station_measurement",
        resource_id=settings.resource_id,
        retrieved_at=fetch.retrieved_at,
        note=(
            "Station measurements published by CPCB. This response contains "
            "no model estimates."
        ),
    )
    aqi = AqiInfo(available=False, value=None, standard="CPCB NAQI", reason=AQI_REASON)

    def respond(status: str, **extra) -> AirCurrentResponse:
        return AirCurrentResponse(
            status=status,
            message=STATUS_MESSAGES[status],
            query=query,
            source=source,
            aqi=aqi,
            coverage=coverage,
            warnings=warnings,
            **extra,
        )

    async def fallback_or_respond(
        status: str,
        *,
        reason: str,
        cpcb_status: str,
    ) -> AirCurrentResponse:
        if settings.open_meteo_fallback_enabled:
            model = await _open_meteo_response(
                open_meteo_client=open_meteo_client,
                latitude=latitude,
                longitude=longitude,
                query=query,
                reason=reason,
                cpcb_status=cpcb_status,
                coverage=coverage,
                warnings=warnings,
            )
            if model is not None:
                return model
        return respond(status)

    # --- decide the status --------------------------------------------------
    if not parsed.stations:
        return await fallback_or_respond(
            "no_data", reason="no_data", cpcb_status="no_data"
        )
    if not located:
        return await fallback_or_respond(
            "no_station_coordinates",
            reason="no_nearby_station",
            cpcb_status="no_station_coordinates",
        )

    in_range = [(d, s) for d, s in located if d <= max_distance_km]
    if not in_range:
        return await fallback_or_respond(
            "no_station_in_range",
            reason="no_nearby_station",
            cpcb_status="no_station_in_range",
        )

    # Walk outwards from the nearest station until one has usable data.
    for distance, station in in_range:
        readings = _build_readings(station, now, settings)
        usable = [r for r in readings.values() if r.available]
        if not usable:
            continue

        # Station time = newest reading that has a known timestamp.
        known_times = [r.observed_at for r in usable if r.observed_at is not None]
        observed_at = max(known_times) if known_times else None
        age = age_in_minutes(observed_at, now)
        is_stale = (age > settings.stale_after_minutes) if age is not None else None

        # A stale reading is not current CPCB data. When fallback is enabled,
        # continue to the next station and then use Open-Meteo if none is fresh.
        if is_stale and settings.open_meteo_fallback_enabled:
            continue

        station_warnings = list(warnings)
        if is_stale:
            station_warnings.append(
                f"The newest reading is {age} minutes old; treat it as out of date."
            )
        if observed_at is None or age is None:
            station_warnings.append(
                "Reading time is missing or invalid, so freshness could not be verified."
            )
        if any(r.unit is None for r in usable):
            station_warnings.append(
                "The feed did not provide measurement units for these values. "
                "They are returned unconverted and without units."
            )
        missing = [r.label for r in readings.values() if not r.available]
        if missing:
            station_warnings.append("No usable value for: " + ", ".join(missing) + ".")

        return AirCurrentResponse(
            status="ok",
            message=STATUS_MESSAGES["ok"],
            query=query,
            source=source,
            station=StationInfo(
                name=station.name,
                city=station.city,
                state=station.state,
                latitude=station.latitude,
                longitude=station.longitude,
                distance_km=round(distance, 1),
            ),
            observed_at=observed_at,
            age_minutes=age,
            is_stale=is_stale,
            pollutants=readings,
            aqi=aqi,
            coverage=coverage,
            warnings=station_warnings,
        )

    return await fallback_or_respond(
        "no_recent_data", reason="no_recent_data", cpcb_status="no_recent_data"
    )
