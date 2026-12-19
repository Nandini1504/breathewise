"""MockTransport tests for the Overpass client."""

import asyncio

import httpx
import pytest

from app.errors import (
    OverpassBadResponseError,
    OverpassRateLimitError,
    OverpassTimeoutError,
    OverpassUnavailableError,
    OverpassUpstreamError,
)
from app.services.overpass_client import build_overpass_query

from .helpers import make_overpass_client


def test_query_uses_two_nwr_selectors_for_node_way_and_relation_coverage():
    query = build_overpass_query(23.0, 77.0, 8.0, 25.0)

    assert query.count("nwr[") == 2
    assert (
        'nwr["leisure"~"^(pitch|track|fitness_station|'
        'recreation_ground|stadium)$"]'
    ) in query
    assert (
        'nwr["sport"]["leisure"~"^(park|playground|sports_centre)$"]'
    ) in query
    assert 'node["' not in query
    assert 'way["' not in query
    assert 'relation["' not in query
    assert "around:8000,23.0,77.0" in query
    assert "[timeout:25]" in query
    assert "out center tags;" in query
    assert "!~" not in query
    assert "swimming" not in query


def test_request_uses_post_form_and_user_agent():
    seen = {}

    def handler(request):
        seen["method"] = request.method
        seen["content_type"] = request.headers["content-type"]
        seen["user_agent"] = request.headers["user-agent"]
        seen["body"] = request.content.decode()
        return httpx.Response(200, json={"elements": []})

    result = asyncio.run(
        make_overpass_client(handler).get_elements(23.0, 77.0, 8.0)
    )

    assert result == []
    assert seen["method"] == "POST"
    assert seen["content_type"].startswith("application/x-www-form-urlencoded")
    assert seen["user_agent"] == "BreatheWise/1.0"
    assert "data=" in seen["body"]
    assert "out+center+tags" in seen["body"]


def test_cache_hit_uses_one_request_for_same_rounded_location():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(200, json={"elements": [{"type": "node"}]})

    client = make_overpass_client(handler)
    asyncio.run(client.get_elements(23.25991, 77.41261, 8.0))
    asyncio.run(client.get_elements(23.25994, 77.41264, 8.0))

    assert len(calls) == 1


def test_cache_expiry_and_entry_limit():
    calls = []
    now = {"t": 0.0}

    def handler(request):
        calls.append(1)
        return httpx.Response(200, json={"elements": []})

    client = make_overpass_client(
        handler,
        clock=lambda: now["t"],
        overpass_cache_ttl_seconds=10,
        overpass_cache_max_entries=2,
    )
    asyncio.run(client.get_elements(1.0, 1.0, 8.0))
    now["t"] = 11.0
    asyncio.run(client.get_elements(1.0, 1.0, 8.0))
    asyncio.run(client.get_elements(2.0, 2.0, 8.0))
    asyncio.run(client.get_elements(3.0, 3.0, 8.0))
    asyncio.run(client.get_elements(1.0, 1.0, 8.0))

    assert len(calls) == 5


@pytest.mark.parametrize(
    "error, expected",
    [
        (httpx.ReadTimeout("timeout"), OverpassTimeoutError),
        (httpx.ConnectError("connect"), OverpassUpstreamError),
        (httpx.Response(429), OverpassRateLimitError),
        (httpx.Response(503), OverpassUnavailableError),
        (httpx.Response(504), OverpassTimeoutError),
        (httpx.Response(500), OverpassUpstreamError),
    ],
)
def test_upstream_error_mapping(error, expected):
    def handler(request):
        if isinstance(error, Exception):
            raise error
        return error

    with pytest.raises(expected):
        asyncio.run(make_overpass_client(handler).get_elements(23.0, 77.0, 8.0))


@pytest.mark.parametrize("error", [TypeError("bad type"), RuntimeError("bug")])
def test_unexpected_request_errors_propagate(error):
    def handler(request):
        raise error

    with pytest.raises(type(error), match=str(error)):
        asyncio.run(make_overpass_client(handler).get_elements(23.0, 77.0, 8.0))


@pytest.mark.parametrize(
    "status",
    [199, 300, 302, 399],
)
def test_non_2xx_status_is_upstream_error(status):
    def handler(request):
        return httpx.Response(status, json={"elements": []})

    with pytest.raises(OverpassUpstreamError):
        asyncio.run(make_overpass_client(handler).get_elements(23.0, 77.0, 8.0))


def test_other_2xx_status_is_accepted():
    def handler(request):
        return httpx.Response(201, json={"elements": []})

    result = asyncio.run(
        make_overpass_client(handler).get_elements(23.0, 77.0, 8.0)
    )

    assert result == []


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, text="not json"),
        httpx.Response(200, json={}),
        httpx.Response(200, json={"elements": "bad"}),
        httpx.Response(200, json={"elements": ["bad"]}),
    ],
)
def test_bad_response_is_not_cached(response):
    calls = []

    def handler(request):
        calls.append(1)
        return response

    client = make_overpass_client(handler)
    with pytest.raises(OverpassBadResponseError):
        asyncio.run(client.get_elements(23.0, 77.0, 8.0))
    with pytest.raises(OverpassBadResponseError):
        asyncio.run(client.get_elements(23.0, 77.0, 8.0))

    assert len(calls) == 2
