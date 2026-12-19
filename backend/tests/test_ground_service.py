"""Tests for source-neutral ground filtering and response construction."""

import asyncio
from datetime import datetime, timezone

from app.config import Settings
from app.schemas import GroundSource, GroundTags
from app.services.ground_source import GroundCandidate, GroundSourceResult
from app.services.ground_service import get_nearby_grounds


class FakeGroundSource:
    def __init__(self, candidates, kind="live_osm"):
        self.result = GroundSourceResult(
            candidates=candidates,
            source=GroundSource(
                kind=kind,
                provider="Test provider",
                retrieved_at=datetime.now(timezone.utc)
                if kind == "live_osm"
                else None,
                attribution="Test attribution",
                note="Test source",
            ),
        )

    async def get_candidates(self, latitude, longitude, radius_km):
        return self.result


def candidate(
    ground_id,
    *,
    latitude=23.0,
    longitude=77.0,
    tags=None,
    legacy_id=None,
    osm_type=None,
    osm_id=None,
):
    return GroundCandidate(
        ground_id=ground_id,
        legacy_id=legacy_id,
        osm_type=osm_type,
        osm_id=osm_id,
        latitude=latitude,
        longitude=longitude,
        tags=tags or GroundTags(),
    )


def discover(candidates, *, sport=None, settings=None, kind="live_osm"):
    return asyncio.run(
        get_nearby_grounds(
            source=FakeGroundSource(candidates, kind=kind),
            settings=settings or Settings(),
            latitude=23.0,
            longitude=77.0,
            radius_km=8.0,
            sport=sport,
        )
    )


def test_normalizes_sports_but_preserves_raw_tag_values():
    result = discover(
        [
            candidate(
                "osm:node:1",
                legacy_id="node/1",
                osm_type="node",
                osm_id=1,
                tags=GroundTags(
                    name="  Exact Name  ",
                    sport="soccer; basketball",
                    leisure="pitch",
                    surface="grass",
                    lit="yes",
                    access="private",
                    fee="no",
                    opening_hours="Mo-Fr 09:00-17:00",
                    operator="  City Council  ",
                ),
            )
        ]
    )
    ground = result.grounds[0]

    assert ground.ground_id == "osm:node:1"
    assert ground.id == "node/1"
    assert ground.sports == ["football", "basketball"]
    assert ground.original_sports == ["soccer", " basketball"]
    assert ground.tags.sport == "soccer; basketball"
    assert ground.tags.name == "  Exact Name  "
    assert ground.tags.surface == "grass"
    assert ground.tags.lit == "yes"
    assert ground.tags.access == "private"
    assert ground.tags.fee == "no"
    assert ground.tags.operator == "  City Council  "
    assert ground.tags.opening_hours == "Mo-Fr 09:00-17:00"
    assert ground.facility_type == "pitch"


def test_mixed_sport_raw_values_are_preserved_for_later_filtering():
    ground = discover(
        [
            candidate(
                "curated:test:one",
                tags=GroundTags(sport="swimming;football"),
            )
        ],
        kind="curated",
    ).grounds[0]

    assert ground.sports == ["swimming", "football"]
    assert ground.original_sports == ["swimming", "football"]
    assert ground.tags.sport == "swimming;football"
    assert ground.id is None
    assert ground.osm_type is None
    assert ground.osm_id is None


def test_missing_tags_are_null_and_generic_facility_does_not_infer_sport():
    ground = discover(
        [candidate("curated:test:one", tags=GroundTags(leisure="pitch"))],
        kind="curated",
    ).grounds[0]

    assert ground.facility_type == "pitch"
    assert ground.sports == []
    assert ground.original_sports == []
    assert ground.name is None
    assert ground.tags.operator is None
    assert ground.tags.sport is None


def test_soccer_filter_matches_normalized_football():
    result = discover(
        [
            candidate("live:1", tags=GroundTags(sport="soccer")),
            candidate("live:2", tags=GroundTags(sport="basketball")),
            candidate("live:3", tags=GroundTags(leisure="pitch")),
        ],
        sport="soccer",
    )

    assert [ground.ground_id for ground in result.grounds] == ["live:1"]
    assert result.query.sport == "football"


def test_distance_sort_and_result_limit_work_for_live_and_curated():
    candidates = [
        candidate("ground:1", latitude=23.03, longitude=77.03),
        candidate("ground:2", latitude=23.01, longitude=77.01),
        candidate("ground:3", latitude=23.02, longitude=77.02),
    ]

    live = discover(
        candidates,
        settings=Settings(ground_max_results=2),
        kind="live_osm",
    )
    curated = discover(
        candidates,
        settings=Settings(ground_max_results=2),
        kind="curated",
    )

    for result in (live, curated):
        assert [ground.ground_id for ground in result.grounds] == [
            "ground:2",
            "ground:3",
        ]
        assert result.grounds[0].distance_km < result.grounds[1].distance_km
        assert result.count == 2


def test_common_service_applies_radius_to_both_sources():
    candidates = [
        candidate("ground:inside", latitude=23.01, longitude=77.01),
        candidate("ground:outside", latitude=24.0, longitude=77.0),
    ]

    for kind in ("live_osm", "curated"):
        result = discover(candidates, kind=kind)
        assert [ground.ground_id for ground in result.grounds] == [
            "ground:inside"
        ]
