"""Load a curated JSON ground dataset as source-neutral candidates."""

import json
import math
from pathlib import Path
from typing import Any

from ..errors import CuratedGroundUnavailableError
from ..schemas import GroundSource
from .ground_source import (
    GroundCandidate,
    GroundSourceResult,
    parse_ground_tags,
)


def _coordinate(record: dict[str, Any]) -> tuple[float, float] | None:
    latitude = record.get("latitude")
    longitude = record.get("longitude")
    if (
        isinstance(latitude, bool)
        or isinstance(longitude, bool)
        or not isinstance(latitude, (int, float))
        or not isinstance(longitude, (int, float))
    ):
        return None
    try:
        latitude = float(latitude)
        longitude = float(longitude)
    except OverflowError:
        return None
    if not math.isfinite(latitude) or not math.isfinite(longitude):
        return None
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        return None
    return latitude, longitude


class CuratedGroundSource:
    """Read a configured curated JSON dataset."""

    def __init__(self, dataset_path: str | None) -> None:
        self._dataset_path = dataset_path

    async def get_candidates(
        self,
        latitude: float,
        longitude: float,
        radius_km: float,
    ) -> GroundSourceResult:
        if not self._dataset_path:
            raise CuratedGroundUnavailableError()

        try:
            payload = json.loads(
                Path(self._dataset_path).read_text(encoding="utf-8")
            )
        except (OSError, UnicodeError, json.JSONDecodeError):
            raise CuratedGroundUnavailableError() from None

        if not isinstance(payload, dict) or not isinstance(
            payload.get("records"), list
        ):
            raise CuratedGroundUnavailableError()

        candidates: list[GroundCandidate] = []
        seen_ids: set[str] = set()
        for record in payload["records"]:
            if not isinstance(record, dict):
                raise CuratedGroundUnavailableError()
            ground_id = record.get("ground_id")
            if not isinstance(ground_id, str) or not ground_id.strip():
                raise CuratedGroundUnavailableError()
            if ground_id in seen_ids:
                raise CuratedGroundUnavailableError()
            coordinate = _coordinate(record)
            if coordinate is None:
                raise CuratedGroundUnavailableError()
            seen_ids.add(ground_id)
            candidate_latitude, candidate_longitude = coordinate
            candidates.append(
                GroundCandidate(
                    ground_id=ground_id,
                    legacy_id=None,
                    osm_type=None,
                    osm_id=None,
                    latitude=candidate_latitude,
                    longitude=candidate_longitude,
                    tags=parse_ground_tags(record.get("tags")),
                )
            )

        dataset_name = payload.get("dataset_name")
        dataset_version = payload.get("dataset_version")
        attribution = payload.get("attribution")
        source = GroundSource(
            kind="curated",
            provider="BreatheWise curated ground dataset",
            retrieved_at=None,
            attribution=attribution
            if isinstance(attribution, str) and attribution
            else None,
            note="Curated ground records; not live OSM data.",
            dataset_name=dataset_name
            if isinstance(dataset_name, str) and dataset_name
            else None,
            dataset_version=dataset_version
            if isinstance(dataset_version, str) and dataset_version
            else None,
        )
        return GroundSourceResult(candidates=candidates, source=source)
