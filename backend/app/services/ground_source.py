"""Source-neutral ground records and source metadata."""

from dataclasses import dataclass
from typing import Literal, Protocol

from ..schemas import GroundSource, GroundTags


@dataclass(frozen=True)
class GroundCandidate:
    ground_id: str
    legacy_id: str | None
    osm_type: Literal["node", "way", "relation"] | None
    osm_id: int | None
    latitude: float
    longitude: float
    tags: GroundTags


@dataclass(frozen=True)
class GroundSourceResult:
    candidates: list[GroundCandidate]
    source: GroundSource


class GroundDataSource(Protocol):
    async def get_candidates(
        self,
        latitude: float,
        longitude: float,
        radius_km: float,
    ) -> GroundSourceResult:
        ...


TAG_KEYS = (
    "name",
    "sport",
    "leisure",
    "surface",
    "lit",
    "access",
    "fee",
    "opening_hours",
    "operator",
)


def parse_ground_tags(raw: object) -> GroundTags:
    """Preserve recognized raw OSM tag strings; everything else is null."""
    tags = raw if isinstance(raw, dict) else {}
    values = {
        key: tags.get(key) if isinstance(tags.get(key), str) else None
        for key in TAG_KEYS
    }
    return GroundTags(**values)
