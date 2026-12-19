"""Endpoint tests for /grounds/nearby."""

import httpx
import pytest

from app.config import Settings
from app.errors import (
    OverpassBadResponseError,
    OverpassRateLimitError,
    OverpassTimeoutError,
    OverpassUnavailableError,
    OverpassUpstreamError,
)
from app.schemas import GroundSource, GroundTags
from app.services.ground_source import GroundCandidate, GroundSourceResult
from app.services.ground_source_selector import GroundSourceSelector

from .helpers import call_ground_source, call_grounds, make_overpass_client


class FakeOverpassClient:
    def __init__(self, error):
        self.error = error

    async def get_elements(self, latitude, longitude, radius_km):
        raise self.error


class FakeGroundSource:
    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error

    async def get_candidates(self, latitude, longitude, radius_km):
        if self.error is not None:
            raise self.error
        return self.result


def response_payload():
    return {
        "elements": [
            {
                "type": "node",
                "id": 9,
                "lat": 23.001,
                "lon": 77.001,
                "tags": {
                    "name": "Test Ground",
                    "sport": "soccer",
                    "leisure": "pitch",
                    "operator": "Council",
                },
            }
        ]
    }


def test_endpoint_response_shape_and_operator_tag():
    client = make_overpass_client(
        lambda request: httpx.Response(200, json=response_payload())
    )
    response = call_grounds(
        client,
        latitude=23.0,
        longitude=77.0,
        radius_km=8,
        sport="soccer",
    )

    assert response.status_code == 200
    body = response.json()
    assert body["query"] == {
        "latitude": 23.0,
        "longitude": 77.0,
        "radius_km": 8.0,
        "sport": "football",
    }
    assert body["count"] == 1
    assert body["source"]["kind"] == "live_osm"
    assert body["source"]["provider"] == "OpenStreetMap via Overpass"
    ground = body["grounds"][0]
    assert ground["ground_id"] == "osm:node:9"
    assert ground["id"] == "node/9"
    assert ground["osm_type"] == "node"
    assert ground["osm_id"] == 9
    assert ground["facility_type"] == "pitch"
    assert ground["sports"] == ["football"]
    assert ground["original_sports"] == ["soccer"]
    assert ground["tags"]["operator"] == "Council"
    assert ground["tags"]["surface"] is None


def test_curated_fallback_response_has_stable_id_and_null_osm_fields():
    curated_result = GroundSourceResult(
        candidates=[
            GroundCandidate(
                ground_id="curated:test:one",
                legacy_id=None,
                osm_type=None,
                osm_id=None,
                latitude=23.001,
                longitude=77.001,
                tags=GroundTags(name="Curated Ground", sport="soccer"),
            )
        ],
        source=GroundSource(
            kind="curated",
            provider="BreatheWise curated ground dataset",
            retrieved_at=None,
            attribution="Test attribution",
            note="Curated ground records; not live OSM data.",
            dataset_name="Test dataset",
            dataset_version="1",
        ),
    )
    source = GroundSourceSelector(
        live_source=FakeGroundSource(error=OverpassTimeoutError()),
        curated_source=FakeGroundSource(result=curated_result),
    )

    response = call_ground_source(
        source,
        latitude=23,
        longitude=77,
        sport="soccer",
    )

    assert response.status_code == 200
    body = response.json()
    assert body["source"]["kind"] == "curated"
    assert body["source"]["retrieved_at"] is None
    assert body["source"]["attribution"] == "Test attribution"
    ground = body["grounds"][0]
    assert ground["ground_id"] == "curated:test:one"
    assert ground["id"] is None
    assert ground["osm_type"] is None
    assert ground["osm_id"] is None
    assert ground["sports"] == ["football"]


@pytest.mark.parametrize(
    "params",
    [
        {"latitude": 91, "longitude": 77},
        {"latitude": 23, "longitude": -181},
        {"latitude": 23, "longitude": 77, "radius_km": 0},
        {"latitude": 23, "longitude": 77, "radius_km": 26},
    ],
)
def test_invalid_query_parameters_return_422(params):
    client = make_overpass_client(
        lambda request: httpx.Response(200, json={"elements": []})
    )
    response = call_grounds(client, **params)

    assert response.status_code == 422


@pytest.mark.parametrize(
    "error, status, code",
    [
        (OverpassTimeoutError(), 504, "overpass_timeout"),
        (OverpassRateLimitError(), 503, "overpass_rate_limited"),
        (OverpassUnavailableError(), 503, "overpass_unavailable"),
        (OverpassUpstreamError(), 502, "overpass_error"),
        (OverpassBadResponseError(), 502, "overpass_bad_response"),
    ],
)
def test_endpoint_error_mapping(error, status, code):
    response = call_grounds(
        FakeOverpassClient(error),
        latitude=23,
        longitude=77,
    )

    assert response.status_code == status
    assert response.json()["error"]["code"] == code


def test_empty_result_is_success():
    client = make_overpass_client(
        lambda request: httpx.Response(200, json={"elements": []})
    )
    response = call_grounds(
        client,
        latitude=23,
        longitude=77,
        sport="unknown",
    )

    assert response.status_code == 200
    assert response.json()["grounds"] == []
    assert response.json()["count"] == 0


def test_settings_override_controls_default_radius():
    client = make_overpass_client(
        lambda request: httpx.Response(200, json={"elements": []})
    )
    response = call_grounds(
        client,
        settings=Settings(ground_default_radius_km=10),
        latitude=23,
        longitude=77,
    )

    assert response.status_code == 200
    assert response.json()["query"]["radius_km"] == 10


def test_settings_override_controls_result_limit():
    payload = {
        "elements": [
            {
                "type": "node",
                "id": index,
                "lat": 23.0 + index / 1000,
                "lon": 77.0,
                "tags": {"sport": "football"},
            }
            for index in range(3)
        ]
    }
    client = make_overpass_client(
        lambda request: httpx.Response(200, json=payload)
    )
    response = call_grounds(
        client,
        settings=Settings(ground_max_results=2),
        latitude=23,
        longitude=77,
    )

    assert response.status_code == 200
    assert response.json()["count"] == 2
