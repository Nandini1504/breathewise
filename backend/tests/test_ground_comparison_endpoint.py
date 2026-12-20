"""Endpoint tests for GET /grounds/compare."""

from datetime import datetime, timezone

import httpx
from fastapi.testclient import TestClient

from app.config import Settings
from app.dependencies import (
    get_ground_comparison_service,
    get_settings,
)
from app.main import create_app
from app.schemas import GroundSource, GroundTags
from app.services.ground_comparison_service import GroundComparisonService
from app.services.ground_source import (
    GroundCandidate,
    GroundSourceResult,
)

from .helpers import make_client, make_open_meteo_client, records_handler, row


OPEN_METEO_PAYLOAD = {
    "latitude": 23.0,
    "longitude": 77.0,
    "current": {
        "time": "2026-12-20T00:00:00Z",
        "pm10": 30.0,
        "pm2_5": 20.0,
        "carbon_monoxide": 200.0,
        "nitrogen_dioxide": 10.0,
        "sulphur_dioxide": 3.0,
        "ozone": 40.0,
        "us_aqi": 52,
    },
    "current_units": {
        "pm10": "μg/m³",
        "pm2_5": "μg/m³",
        "carbon_monoxide": "μg/m³",
        "nitrogen_dioxide": "μg/m³",
        "sulphur_dioxide": "μg/m³",
        "ozone": "μg/m³",
    },
}


class FakeGroundSource:
    def __init__(self, candidates):
        self._result = GroundSourceResult(
            candidates=candidates,
            source=GroundSource(
                kind="live_osm",
                provider="Test OSM",
                retrieved_at=datetime.now(timezone.utc),
                attribution="Test attribution",
                note="Test grounds",
            ),
        )

    async def get_candidates(self, latitude, longitude, radius_km):
        return self._result


def candidate(
    ground_id="osm:node:1",
    *,
    latitude=23.0,
    longitude=77.0,
    sport="football",
):
    return GroundCandidate(
        ground_id=ground_id,
        legacy_id="node/1",
        osm_type="node",
        osm_id=1,
        latitude=latitude,
        longitude=longitude,
        tags=GroundTags(name="Test Ground", sport=sport, leisure="pitch"),
    )


def comparison_service(candidates=None, records=None, open_meteo_payload=None):
    if candidates is None:
        candidates = [candidate()]
    if records is None:
        records = [row("Test Station", "PM10", "93")]
    if open_meteo_payload is None:
        open_meteo_payload = OPEN_METEO_PAYLOAD

    def open_meteo_handler(request):
        return httpx.Response(200, json=open_meteo_payload)

    return GroundComparisonService(
        ground_source=FakeGroundSource(candidates),
        cpcb_client=make_client(records_handler(records)),
        open_meteo_client=make_open_meteo_client(open_meteo_handler),
        settings=Settings(),
    )


def call_compare(service, *, settings=None, **params):
    app = create_app()
    app.dependency_overrides[get_ground_comparison_service] = lambda: service
    app.dependency_overrides[get_settings] = lambda: settings or Settings()
    with TestClient(app) as client:
        return client.get("/grounds/compare", params=params)


def test_endpoint_response_shape_and_query():
    response = call_compare(
        comparison_service(),
        latitude=23.0,
        longitude=77.0,
        radius_km=8,
        sport="football",
    )

    assert response.status_code == 200
    body = response.json()
    assert body["query"]["sport"] == "football"
    assert body["query"]["weights_version"].startswith("1.0")
    assert body["count"] == 1
    ground = body["grounds"][0]
    assert ground["suitability"]["status"] == "sport_tagged"
    assert ground["open_meteo"]["standard"] == "US AQI"
    assert ground["open_meteo"]["value"] == 52
    assert ground["scores"]["metrics"]["weather_suitability"] is None
    assert ground["scores"]["overall"]["missing_metrics"] == [
        "weather_suitability"
    ]
    assert ground["scores"]["overall"]["partial_metrics"] == []
    assert ground["scores"]["overall"]["invalid_coverage_metrics"] == []
    assert ground["safety"]["medical_safety_claim"] is False


def test_soccer_alias_is_normalized_and_potential_ground_remains_visible():
    response = call_compare(
        comparison_service(candidates=[candidate(sport="basketball")]),
        latitude=23.0,
        longitude=77.0,
        sport="soccer",
    )

    assert response.status_code == 200
    body = response.json()
    assert body["query"]["sport"] == "football"
    assert body["grounds"][0]["suitability"]["status"] == "potential_unverified"
    assert body["grounds"][0]["suitability"]["verified_sport_suitable"] is False


def test_unsupported_sport_and_invalid_query_return_422():
    service = comparison_service()
    unsupported = call_compare(
        service,
        latitude=23.0,
        longitude=77.0,
        sport="hockey",
    )
    invalid = call_compare(
        service,
        latitude=91,
        longitude=77,
        sport="football",
    )
    excessive_radius = call_compare(
        service,
        latitude=23,
        longitude=77,
        radius_km=26,
        sport="football",
    )

    assert unsupported.status_code == 422
    assert invalid.status_code == 422
    assert excessive_radius.status_code == 422


def test_limit_is_validated_against_existing_ground_limit():
    response = call_compare(
        comparison_service(),
        latitude=23,
        longitude=77,
        sport="football",
        limit=101,
        settings=Settings(ground_max_results=100),
    )

    assert response.status_code == 422
