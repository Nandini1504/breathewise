"""Tests for live Overpass and curated ground source adapters."""

import asyncio
import json

import pytest

from app.errors import CuratedGroundUnavailableError
from app.services.curated_ground_source import CuratedGroundSource
from app.services.overpass_ground_source import OverpassGroundSource


class FakeOverpassClient:
    def __init__(self, elements):
        self.elements = elements

    async def get_elements(self, latitude, longitude, radius_km):
        return self.elements


def element(
    osm_id,
    *,
    osm_type="node",
    lat=23.0,
    lon=77.0,
    tags=None,
    center=None,
):
    result = {"type": osm_type, "id": osm_id, "tags": tags or {}}
    if osm_type == "node":
        result.update(lat=lat, lon=lon)
    else:
        result["center"] = center or {"lat": lat, "lon": lon}
    return result


def test_overpass_source_preserves_legacy_ids_and_metadata():
    source = OverpassGroundSource(
        FakeOverpassClient(
            [
                element(
                    9,
                    tags={
                        "name": "Test Ground",
                        "sport": "soccer",
                        "leisure": "pitch",
                        "surface": "grass",
                        "lit": "yes",
                        "access": "private",
                        "fee": "no",
                        "opening_hours": "Mo-Fr 09:00-17:00",
                        "operator": "Council",
                    },
                )
            ]
        )
    )

    result = asyncio.run(source.get_candidates(23.0, 77.0, 8.0))
    candidate = result.candidates[0]

    assert candidate.ground_id == "osm:node:9"
    assert candidate.legacy_id == "node/9"
    assert candidate.osm_type == "node"
    assert candidate.osm_id == 9
    assert candidate.tags.name == "Test Ground"
    assert candidate.tags.sport == "soccer"
    assert candidate.tags.leisure == "pitch"
    assert candidate.tags.surface == "grass"
    assert candidate.tags.lit == "yes"
    assert candidate.tags.access == "private"
    assert candidate.tags.fee == "no"
    assert candidate.tags.opening_hours == "Mo-Fr 09:00-17:00"
    assert candidate.tags.operator == "Council"
    assert result.source.kind == "live_osm"
    assert result.source.provider == "OpenStreetMap via Overpass"
    assert result.source.attribution == "© OpenStreetMap contributors"


def test_overpass_source_deduplicates_and_skips_invalid_coordinates():
    source = OverpassGroundSource(
        FakeOverpassClient(
            [
                element(1, tags={"sport": "soccer"}),
                element(
                    1,
                    tags={"name": "Richer", "sport": "soccer"},
                ),
                element(2, lat=91, lon=77),
                element(3, lat=23, lon=181),
                element(4, lat=23, lon=77),
            ]
        )
    )

    result = asyncio.run(source.get_candidates(23.0, 77.0, 8.0))

    assert len(result.candidates) == 2
    richer = next(c for c in result.candidates if c.osm_id == 1)
    assert richer.tags.name == "Richer"
    assert {c.osm_id for c in result.candidates} == {1, 4}


def test_overpass_source_supports_way_and_relation_centers():
    source = OverpassGroundSource(
        FakeOverpassClient(
            [
                element(10, osm_type="way", lat=23.01, lon=77.01),
                element(
                    11,
                    osm_type="relation",
                    center={"lat": 23.02, "lon": 77.02},
                ),
            ]
        )
    )

    result = asyncio.run(source.get_candidates(23.0, 77.0, 8.0))

    assert [c.osm_type for c in result.candidates] == ["way", "relation"]
    assert result.candidates[0].latitude == 23.01
    assert result.candidates[1].longitude == 77.02


def test_curated_source_maps_stable_ids_and_null_osm_fields(tmp_path):
    dataset = tmp_path / "grounds.json"
    dataset.write_text(
        json.dumps(
            {
                "dataset_name": "Test curated grounds",
                "dataset_version": "1",
                "attribution": "Test attribution",
                "records": [
                    {
                        "ground_id": "curated:test:one",
                        "latitude": 23.001,
                        "longitude": 77.001,
                        "tags": {
                            "name": "Curated Ground",
                            "sport": "soccer;basketball",
                            "leisure": "pitch",
                            "operator": "Council",
                        },
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    result = asyncio.run(
        CuratedGroundSource(str(dataset)).get_candidates(23.0, 77.0, 8.0)
    )
    candidate = result.candidates[0]

    assert candidate.ground_id == "curated:test:one"
    assert candidate.legacy_id is None
    assert candidate.osm_type is None
    assert candidate.osm_id is None
    assert candidate.tags.name == "Curated Ground"
    assert candidate.tags.sport == "soccer;basketball"
    assert candidate.tags.surface is None
    assert candidate.tags.operator == "Council"
    assert result.source.kind == "curated"
    assert result.source.provider == "BreatheWise curated ground dataset"
    assert result.source.retrieved_at is None
    assert result.source.attribution == "Test attribution"
    assert result.source.dataset_name == "Test curated grounds"
    assert result.source.dataset_version == "1"


@pytest.mark.parametrize(
    "latitude, longitude",
    [
        (10**400, 77.0),
        (23.0, 10**400),
    ],
)
def test_curated_source_rejects_coordinate_overflow(tmp_path, latitude, longitude):
    dataset = tmp_path / "grounds.json"
    dataset.write_text(
        json.dumps(
            {
                "records": [
                    {
                        "ground_id": "curated:test:overflow",
                        "latitude": latitude,
                        "longitude": longitude,
                        "tags": {},
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(CuratedGroundUnavailableError):
        asyncio.run(
            CuratedGroundSource(str(dataset)).get_candidates(23.0, 77.0, 8.0)
        )
