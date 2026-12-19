"""Adapt existing Overpass elements to source-neutral ground candidates."""

from datetime import datetime, timezone
from typing import Any

from ..schemas import GroundSource
from .ground_source import (
    GroundCandidate,
    GroundSourceResult,
    parse_ground_tags,
)
from .overpass_client import OverpassClient


def _coordinate(element: dict[str, Any]) -> tuple[float, float] | None:
    if element.get("type") == "node":
        latitude = element.get("lat")
        longitude = element.get("lon")
    else:
        center = element.get("center")
        if not isinstance(center, dict):
            return None
        latitude = center.get("lat")
        longitude = center.get("lon")

    if (
        isinstance(latitude, bool)
        or isinstance(longitude, bool)
        or not isinstance(latitude, (int, float))
        or not isinstance(longitude, (int, float))
    ):
        return None
    latitude = float(latitude)
    longitude = float(longitude)
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        return None
    return latitude, longitude


def _parse_element(element: dict[str, Any]) -> GroundCandidate | None:
    osm_type = element.get("type")
    osm_id = element.get("id")
    if osm_type not in ("node", "way", "relation") or isinstance(osm_id, bool):
        return None
    if not isinstance(osm_id, int):
        return None
    coordinate = _coordinate(element)
    if coordinate is None:
        return None
    latitude, longitude = coordinate
    return GroundCandidate(
        ground_id=f"osm:{osm_type}:{osm_id}",
        legacy_id=f"{osm_type}/{osm_id}",
        osm_type=osm_type,
        osm_id=osm_id,
        latitude=latitude,
        longitude=longitude,
        tags=parse_ground_tags(element.get("tags")),
    )


def _deduplicate(elements: list[dict[str, Any]]) -> list[GroundCandidate]:
    candidates: dict[tuple[str, int], GroundCandidate] = {}
    qualities: dict[tuple[str, int], int] = {}
    for element in elements:
        candidate = _parse_element(element)
        if candidate is None:
            continue
        key = (candidate.osm_type, candidate.osm_id)
        quality = sum(
            value is not None
            for value in candidate.tags.model_dump().values()
        )
        if key not in candidates or quality > qualities[key]:
            candidates[key] = candidate
            qualities[key] = quality
    return list(candidates.values())


class OverpassGroundSource:
    """Wrap the existing Overpass client without changing its behavior."""

    def __init__(self, client: OverpassClient) -> None:
        self._client = client

    async def get_candidates(
        self,
        latitude: float,
        longitude: float,
        radius_km: float,
    ) -> GroundSourceResult:
        elements = await self._client.get_elements(
            latitude, longitude, radius_km
        )
        source = GroundSource(
            kind="live_osm",
            provider="OpenStreetMap via Overpass",
            retrieved_at=datetime.now(timezone.utc),
            attribution="© OpenStreetMap contributors",
            note=(
                "OpenStreetMap data is community-maintained and may be "
                "incomplete."
            ),
        )
        return GroundSourceResult(
            candidates=_deduplicate(elements),
            source=source,
        )
