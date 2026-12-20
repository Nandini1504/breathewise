
"""Source-neutral orchestration for the ground comparison MVP."""

import math
from datetime import datetime, timezone

from ..config import Settings
from ..errors import (
    ApiKeyMissingError,
    UpstreamBadResponseError,
    UpstreamAuthError,
    UpstreamError,
    UpstreamRateLimitError,
    UpstreamTimeoutError,
)
from ..schemas import (
    GroundComparisonCoverage,
    GroundComparisonGround,
    GroundComparisonMetric,
    GroundComparisonOverall,
    GroundComparisonQuery,
    GroundComparisonRecommendation,
    GroundComparisonResponse,
    GroundComparisonSafety,
    GroundComparisonScores,
    GroundComparisonSourceInfo,
    GroundComparisonSources,
    GroundCpcbObservation,
    GroundOpenMeteoObservation,
    GroundSuitability,
    AqiInfo,
    PollutantReading,
    StationInfo,
)
from .comparison_scoring import (
    MetricScore,
    accessibility_score,
    air_quality_score,
    data_confidence_score,
    overall_score,
    us_aqi_category,
)
from .comparison_weights import WEIGHTS_VERSION, get_sport_weights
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
from .ground_source import GroundCandidate, GroundDataSource
from .ground_service import normalized_sports, normalize_sport, original_sports
from .open_meteo_client import (
    OpenMeteoClient,
    OpenMeteoResult,
    OpenMeteoUnavailableError,
)
from .weather_scoring import WeatherInput, weather_suitability_score


_FUTURE_TOLERANCE_MINUTES = 10

_CPCB_FALLBACK_ERRORS = (
    ApiKeyMissingError,
    UpstreamAuthError,
    UpstreamTimeoutError,
    UpstreamError,
    UpstreamBadResponseError,
    UpstreamRateLimitError,
)


def _age_minutes(observed_at: datetime | None, now: datetime) -> int | None:
    if observed_at is None:
        return None

    minutes = (now - observed_at).total_seconds() / 60

    if minutes < -_FUTURE_TOLERANCE_MINUTES:
        return None

    return max(0, int(minutes))


def _pollutant_reading(
    label: str,
    record: PollutantRecord | None,
    now: datetime,
    settings: Settings,
) -> PollutantReading:
    if record is None:
        return PollutantReading(
            label=label,
            available=False,
            note="Not reported by this station.",
        )

    age = _age_minutes(record.observed_at, now)
    is_stale = age > settings.stale_after_minutes if age is not None else None

    common = {
        "label": label,
        "unit": record.unit,
        "observed_at": record.observed_at,
        "age_minutes": age,
        "is_stale": is_stale,
        "quality_flags": record.quality_flags(),
    }

    if record.average is None:
        return PollutantReading(
            **common,
            available=False,
            minimum=record.minimum,
            maximum=record.maximum,
            note="No numeric average was reported.",
        )

    return PollutantReading(
        **common,
        available=True,
        average=record.average,
        minimum=record.minimum,
        maximum=record.maximum,
    )


def _pollutant_readings(
    station: Station,
    now: datetime,
    settings: Settings,
) -> dict[str, PollutantReading]:
    readings = {
        key: _pollutant_reading(
            POLLUTANT_LABELS[key],
            station.pollutants.get(key),
            now,
            settings,
        )
        for key in CORE_POLLUTANTS
    }

    for key, record in station.pollutants.items():
        if key not in readings:
            readings[key] = _pollutant_reading(
                record.label,
                record,
                now,
                settings,
            )

    return readings


def _cpcb_observation(
    *,
    station: Station,
    distance_km: float,
    now: datetime,
    settings: Settings,
) -> GroundCpcbObservation:
    readings = _pollutant_readings(station, now, settings)

    known_times = [
        reading.observed_at
        for reading in readings.values()
        if reading.observed_at is not None
    ]

    observed_at = max(known_times) if known_times else None
    age = _age_minutes(observed_at, now)
    is_stale = age > settings.stale_after_minutes if age is not None else None

    return GroundCpcbObservation(
        station=StationInfo(
            name=station.name,
            city=station.city,
            state=station.state,
            latitude=station.latitude,
            longitude=station.longitude,
            distance_km=round(distance_km, 1),
        ),
        station_to_ground_distance_km=round(distance_km, 1),
        observed_at=observed_at,
        age_minutes=age,
        is_stale=is_stale,
        pollutants=readings,
        aqi=AqiInfo(
            available=False,
            value=None,
            standard="CPCB NAQI",
            reason=(
                "CPCB NAQI is not supplied by the current CPCB service. "
                "Pollutant observations are preserved without calculating NAQI."
            ),
        ),
    )


def _nearest_cpcb_station(
    *,
    latitude: float,
    longitude: float,
    parsed: ParseResult,
    max_distance_km: float,
) -> tuple[Station, float] | None:
    candidates: list[tuple[float, Station]] = []

    for station in parsed.stations:
        if not station.has_coordinates:
            continue

        if not any(
            record.average is not None
            for record in station.pollutants.values()
        ):
            continue

        distance = haversine_km(
            latitude,
            longitude,
            station.latitude,
            station.longitude,
        )

        if distance <= max_distance_km:
            candidates.append((distance, station))

    if not candidates:
        return None

    candidates.sort(key=lambda item: item[0])

    return candidates[0][1], candidates[0][0]


def _open_meteo_observation(
    result: OpenMeteoResult | None,
) -> GroundOpenMeteoObservation:
    if result is None:
        return GroundOpenMeteoObservation(
            available=False,
            reason="Open-Meteo US AQI was unavailable.",
        )

    available = result.us_aqi is not None

    category = (
        us_aqi_category(result.us_aqi)
        if result.us_aqi is not None
        else None
    )

    return GroundOpenMeteoObservation(
        available=available,
        value=result.us_aqi,
        category=category,
        valid_at=result.valid_at,
        retrieved_at=result.retrieved_at,
        grid_latitude=result.grid_latitude,
        grid_longitude=result.grid_longitude,
        attribution=result.attribution,
        reason=(
            "Open-Meteo supplied a US AQI model estimate."
            if available
            else "Open-Meteo did not supply a usable US AQI value."
        ),
    )


def _field_verification(candidate: GroundCandidate, sport: str) -> bool:
    metadata = getattr(candidate, "field_verification", None)

    if metadata is None:
        metadata = getattr(candidate, "verification", None)

    if metadata is None:
        return False

    if isinstance(metadata, dict):
        status = metadata.get("status")
        verified_sport = metadata.get("sport")
    else:
        status = getattr(metadata, "status", None)
        verified_sport = getattr(metadata, "sport", None)

    if status not in {"verified", "field_verified"}:
        return False

    return (
        normalize_sport(str(verified_sport)) == sport
        if verified_sport
        else False
    )


def _suitability(candidate: GroundCandidate, sport: str) -> GroundSuitability:
    if _field_verification(candidate, sport):
        return GroundSuitability(
            status="field_verified",
            verified_sport_suitable=True,
            reason="Explicit field-verification metadata confirms this sport.",
        )

    if sport in normalized_sports(candidate.tags.sport):
        return GroundSuitability(
            status="sport_tagged",
            verified_sport_suitable=False,
            reason=(
                "An explicit matching sport tag exists; "
                "field suitability is unverified."
            ),
        )

    return GroundSuitability(
        status="potential_unverified",
        verified_sport_suitable=False,
        reason=(
            "Matching sport evidence is absent or insufficient; "
            "field suitability is unverified."
        ),
    )


def _metric(metric: MetricScore | None) -> GroundComparisonMetric | None:
    if metric is None:
        return None

    return GroundComparisonMetric(
        available=True,
        value=metric.value,
        reason=metric.reason,
        details=metric.details,
    )


def _data_confidence(
    *,
    cpcb: GroundCpcbObservation | None,
    open_meteo: OpenMeteoResult | None,
    ground_latitude: float,
    ground_longitude: float,
    settings: Settings,
    now: datetime,
) -> MetricScore | None:
    if open_meteo is not None:
        distance = None

        if (
            open_meteo.grid_latitude is not None
            and open_meteo.grid_longitude is not None
        ):
            distance = haversine_km(
                ground_latitude,
                ground_longitude,
                open_meteo.grid_latitude,
                open_meteo.grid_longitude,
            )

        available_values = sum(
            value is not None for value in open_meteo.values.values()
        )

        return data_confidence_score(
            freshness_minutes=_age_minutes(open_meteo.valid_at, now),
            stale_after_minutes=settings.stale_after_minutes,
            max_age_minutes=settings.max_age_minutes,
            distance_km=distance,
            completeness=available_values / 6.0,
            provenance="open_meteo",
        )

    if cpcb is not None:
        available_values = sum(
            reading.available for reading in cpcb.pollutants.values()
        )

        return data_confidence_score(
            freshness_minutes=cpcb.age_minutes,
            stale_after_minutes=settings.stale_after_minutes,
            max_age_minutes=settings.max_age_minutes,
            distance_km=cpcb.station_to_ground_distance_km,
            completeness=available_values / 6.0,
            provenance="cpcb",
        )

    return None


def _safety(us_aqi: int | None) -> GroundComparisonSafety:
    if us_aqi is None:
        return GroundComparisonSafety(
            status="unknown",
            hazardous=False,
            warnings=["Critical air-quality information is unavailable."],
            medical_safety_claim=False,
        )

    if us_aqi >= 301:
        return GroundComparisonSafety(
            status="blocked",
            hazardous=True,
            warnings=[
                "Hazardous US AQI: the independent safety gate blocks recommendation."
            ],
            medical_safety_claim=False,
        )

    if us_aqi >= 151:
        status = "warning"
        warning = (
            "US AQI is unhealthy or very unhealthy; "
            "do not treat this as medically safe."
        )
    elif us_aqi >= 101:
        status = "warning"
        warning = "US AQI is unhealthy for sensitive groups."
    elif us_aqi >= 51:
        status = "caution"
        warning = "US AQI is Moderate; this does not establish medical safety."
    else:
        status = "informational"
        warning = (
            "US AQI is Good, but the index does not establish medical safety."
        )

    return GroundComparisonSafety(
        status=status,
        hazardous=False,
        warnings=[warning],
        medical_safety_claim=False,
    )


def _recommendation(
    *,
    overall: GroundComparisonOverall,
    safety: GroundComparisonSafety,
) -> GroundComparisonRecommendation:
    if safety.hazardous:
        return GroundComparisonRecommendation(
            status="not_recommended",
            reason="Hazardous air independently blocks recommendation.",
        )

    if overall.status == "insufficient":
        return GroundComparisonRecommendation(
            status="no_recommendation",
            reason="Critical air-quality information is insufficient.",
        )

    return GroundComparisonRecommendation(
        status="consider_with_caution",
        reason=(
            "The provisional score is available, but the ground is not "
            "verified medically safe or sport-suitable."
        ),
    )


def _coverage(
    fetch: RawFetchResult | None,
    parsed: ParseResult | None,
) -> GroundComparisonCoverage:
    if fetch is None or parsed is None:
        return GroundComparisonCoverage(
            records_fetched=0,
            pages_fetched=0,
            possibly_truncated=False,
            stations_in_feed=0,
            stations_with_coordinates=0,
            note="CPCB coverage is unavailable.",
        )

    located = sum(station.has_coordinates for station in parsed.stations)

    return GroundComparisonCoverage(
        records_fetched=len(fetch.records),
        pages_fetched=fetch.pages_fetched,
        possibly_truncated=fetch.possibly_truncated,
        stations_in_feed=len(parsed.stations),
        stations_with_coordinates=located,
        note=(
            "Based only on records returned by the CPCB feed. "
            "Complete Pan-India coverage has not been verified."
        ),
    )


def _weather_warning(
    grounds: list[GroundComparisonGround],
) -> str | None:
    """Describe weather availability from the metrics actually produced."""

    partial = False
    unavailable = False

    for ground in grounds:
        metric = ground.scores.metrics.get("weather_suitability")

        if metric is None:
            unavailable = True
            continue

        coverage = metric.details.get("factor_coverage")

        if (
            isinstance(coverage, bool)
            or not isinstance(coverage, (int, float))
            or not math.isfinite(float(coverage))
            or coverage <= 0
            or coverage > 1
        ):
            unavailable = True
        elif coverage < 1:
            partial = True

    if partial and unavailable:
        return (
            "Weather suitability is partial for some grounds and unavailable "
            "for others."
        )

    if partial:
        return (
            "Weather suitability is partial for one or more grounds; "
            "missing or invalid factors were excluded."
        )

    if unavailable:
        return "Weather suitability is unavailable for one or more grounds."

    return None


class GroundComparisonService:
    """Fetch sources once and build one comparison per ground."""

    def __init__(
        self,
        *,
        ground_source: GroundDataSource,
        cpcb_client: CpcbClient,
        open_meteo_client: OpenMeteoClient,
        settings: Settings,
    ) -> None:
        self._ground_source = ground_source
        self._cpcb_client = cpcb_client
        self._open_meteo_client = open_meteo_client
        self._settings = settings

    async def compare(
        self,
        *,
        latitude: float,
        longitude: float,
        radius_km: float,
        sport: str,
        max_station_distance_km: float,
        limit: int,
        now: datetime | None = None,
        weather_by_ground: dict[str, WeatherInput] | None = None,
    ) -> GroundComparisonResponse:
        now = now or datetime.now(timezone.utc)
        sport = normalize_sport(sport)
        weights = get_sport_weights(sport)

        source_result = await self._ground_source.get_candidates(
            latitude,
            longitude,
            radius_km,
        )

        # Keep all nearby grounds visible.
        # Suitability is classified separately using explicit sport evidence.
        candidates = [
            (
                haversine_km(
                    latitude,
                    longitude,
                    candidate.latitude,
                    candidate.longitude,
                ),
                candidate,
            )
            for candidate in source_result.candidates
            if haversine_km(
                latitude,
                longitude,
                candidate.latitude,
                candidate.longitude,
            )
            <= radius_km
        ]

        candidates.sort(key=lambda item: item[0])
        candidates = candidates[:limit]

        fetch: RawFetchResult | None = None
        parsed: ParseResult | None = None
        cpcb_error: Exception | None = None

        try:
            fetch = await self._cpcb_client.get_records()
            parsed = parse_records(fetch.records)
        except _CPCB_FALLBACK_ERRORS as error:
            cpcb_error = error

        ground_results: list[GroundComparisonGround] = []
        open_meteo_available = False
        open_meteo_error = False

        for distance, candidate in candidates:
            cpcb = None

            if parsed is not None:
                nearest = _nearest_cpcb_station(
                    latitude=candidate.latitude,
                    longitude=candidate.longitude,
                    parsed=parsed,
                    max_distance_km=max_station_distance_km,
                )

                if nearest is not None:
                    station, station_distance = nearest

                    cpcb = _cpcb_observation(
                        station=station,
                        distance_km=station_distance,
                        now=now,
                        settings=self._settings,
                    )

            open_meteo_result = None

            try:
                open_meteo_result = await self._open_meteo_client.get_estimate(
                    candidate.latitude,
                    candidate.longitude,
                )
                open_meteo_available = True
            except OpenMeteoUnavailableError:
                open_meteo_error = True

            open_meteo = _open_meteo_observation(open_meteo_result)

            air_metric = (
                air_quality_score(open_meteo_result.us_aqi)
                if open_meteo_result is not None
                and open_meteo_result.us_aqi is not None
                else None
            )

            confidence_metric = _data_confidence(
                cpcb=cpcb,
                open_meteo=open_meteo_result,
                ground_latitude=candidate.latitude,
                ground_longitude=candidate.longitude,
                settings=self._settings,
                now=now,
            )

            accessibility = accessibility_score(
                distance_km=distance,
                access=candidate.tags.access,
                fee=candidate.tags.fee,
            )

            weather_input = (
                weather_by_ground.get(candidate.ground_id)
                if weather_by_ground is not None
                else None
            )

            weather_metric = (
                weather_suitability_score(
                    weather=weather_input,
                    sport=sport,
                    now=now,
                )
                if weather_input is not None
                else None
            )

            metric_scores = {
                "air_quality": air_metric,
                "data_confidence": confidence_metric,
                "weather_suitability": weather_metric,
                "accessibility": accessibility,
            }

            overall = overall_score(
                metric_scores=metric_scores,
                weights=weights,
            )

            overall_schema = GroundComparisonOverall(
                status=overall.status,
                value=overall.value,
                coverage=overall.coverage,
                confidence=overall.confidence,
                available_weight=overall.available_weight,
                missing_metrics=overall.missing_metrics,
                partial_metrics=overall.partial_metrics,
                invalid_coverage_metrics=overall.invalid_coverage_metrics,
            )

            scores = GroundComparisonScores(
                metrics={
                    "air_quality": _metric(air_metric),
                    "data_confidence": _metric(confidence_metric),
                    "weather_suitability": _metric(weather_metric),
                    "accessibility": _metric(accessibility),
                },
                overall=overall_schema,
            )

            safety = _safety(
                open_meteo_result.us_aqi
                if open_meteo_result is not None
                else None
            )

            recommendation = _recommendation(
                overall=overall_schema,
                safety=safety,
            )

            warnings = []

            if cpcb is not None and cpcb.is_stale:
                warnings.append("CPCB observation is stale but preserved.")

            if cpcb is not None and any(
                reading.unit is None
                for reading in cpcb.pollutants.values()
                if reading.available
            ):
                warnings.append(
                    "CPCB measurement units are missing; "
                    "no pollutant score was calculated."
                )

            if open_meteo_result is None:
                warnings.append("Open-Meteo US AQI was unavailable.")

            ground_results.append(
                GroundComparisonGround(
                    ground_id=candidate.ground_id,
                    id=candidate.legacy_id,
                    osm_type=candidate.osm_type,
                    osm_id=candidate.osm_id,
                    name=candidate.tags.name,
                    latitude=candidate.latitude,
                    longitude=candidate.longitude,
                    distance_from_user_km=round(distance, 1),
                    facility_type=candidate.tags.leisure,
                    sports=normalized_sports(candidate.tags.sport),
                    original_sports=original_sports(candidate.tags.sport),
                    tags=candidate.tags,
                    suitability=_suitability(candidate, sport),
                    cpcb=cpcb,
                    open_meteo=open_meteo,
                    scores=scores,
                    safety=safety,
                    recommendation=recommendation,
                    warnings=warnings,
                )
            )

        if cpcb_error is not None and not open_meteo_available:
            raise cpcb_error

        global_warnings = []

        if cpcb_error is not None:
            global_warnings.append(
                f"CPCB unavailable: {cpcb_error.message}"
            )

        if open_meteo_error:
            global_warnings.append(
                "Open-Meteo was unavailable for one or more grounds."
            )

        weather_warning = _weather_warning(ground_results)

        if weather_warning is not None:
            global_warnings.append(weather_warning)

        cpcb_source = GroundComparisonSourceInfo(
            provider="CPCB real-time air quality feed via data.gov.in",
            kind="station_measurement",
            available=cpcb_error is None,
            retrieved_at=fetch.retrieved_at if fetch is not None else None,
            reason=cpcb_error.message if cpcb_error is not None else None,
        )

        open_meteo_source = GroundComparisonSourceInfo(
            provider="Open-Meteo Air Quality API",
            kind="model_estimate",
            available=open_meteo_available,
            reason=(
                None
                if open_meteo_available
                else "Open-Meteo estimates were unavailable."
            ),
        )

        return GroundComparisonResponse(
            query=GroundComparisonQuery(
                latitude=latitude,
                longitude=longitude,
                radius_km=radius_km,
                sport=sport,
                max_station_distance_km=max_station_distance_km,
                limit=limit,
                weights_version=WEIGHTS_VERSION,
            ),
            sources=GroundComparisonSources(
                grounds=source_result.source,
                cpcb=cpcb_source,
                open_meteo=open_meteo_source,
            ),
            coverage=_coverage(fetch, parsed),
            grounds=ground_results,
            count=len(ground_results),
            warnings=global_warnings,
        )
