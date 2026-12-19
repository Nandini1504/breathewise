"""Normalize, filter and sort source-neutral ground candidates."""

from ..config import Settings
from ..schemas import (
    GroundDiscoveryResponse,
    GroundQuery,
    GroundResult,
)
from .geo import haversine_km
from .ground_source import GroundDataSource


def normalize_sport(value: str) -> str:
    """Normalize one sport value without changing raw tag values."""
    normalized = value.strip().lower()
    return "football" if normalized == "soccer" else normalized


def normalized_sports(raw_sport: str | None) -> list[str]:
    if raw_sport is None:
        return []
    values: list[str] = []
    seen: set[str] = set()
    for raw_value in raw_sport.split(";"):
        normalized = normalize_sport(raw_value)
        if normalized and normalized not in seen:
            seen.add(normalized)
            values.append(normalized)
    return values


def original_sports(raw_sport: str | None) -> list[str]:
    if raw_sport is None:
        return []
    return raw_sport.split(";")


async def get_nearby_grounds(
    *,
    source: GroundDataSource,
    settings: Settings,
    latitude: float,
    longitude: float,
    radius_km: float,
    sport: str | None,
) -> GroundDiscoveryResponse:
    """Fetch, filter and sort candidates from either ground source."""
    source_result = await source.get_candidates(
        latitude, longitude, radius_km
    )
    requested_sport = normalize_sport(sport) if sport else None
    if requested_sport == "":
        requested_sport = None
    grounds: list[GroundResult] = []

    for candidate in source_result.candidates:
        distance_km = haversine_km(
            latitude,
            longitude,
            candidate.latitude,
            candidate.longitude,
        )
        if distance_km > radius_km:
            continue
        sports = normalized_sports(candidate.tags.sport)
        if requested_sport and requested_sport not in sports:
            continue
        grounds.append(
            GroundResult(
                ground_id=candidate.ground_id,
                id=candidate.legacy_id,
                osm_type=candidate.osm_type,
                osm_id=candidate.osm_id,
                name=candidate.tags.name,
                latitude=candidate.latitude,
                longitude=candidate.longitude,
                distance_km=distance_km,
                facility_type=candidate.tags.leisure,
                sports=sports,
                original_sports=original_sports(candidate.tags.sport),
                tags=candidate.tags,
            )
        )

    grounds.sort(key=lambda ground: ground.distance_km)
    grounds = grounds[: settings.ground_max_results]
    return GroundDiscoveryResponse(
        query=GroundQuery(
            latitude=latitude,
            longitude=longitude,
            radius_km=radius_km,
            sport=requested_sport,
        ),
        source=source_result.source,
        grounds=grounds,
        count=len(grounds),
    )
