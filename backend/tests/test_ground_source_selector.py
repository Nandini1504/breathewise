"""Tests for live-first source selection and curated fallback."""

import asyncio
from datetime import datetime, timezone

import pytest

from app.errors import (
    CuratedGroundUnavailableError,
    OverpassBadResponseError,
    OverpassRateLimitError,
    OverpassTimeoutError,
    OverpassUnavailableError,
    OverpassUpstreamError,
)
from app.schemas import GroundSource
from app.services.ground_source import GroundSourceResult
from app.services.ground_source_selector import GroundSourceSelector


def source_result(kind):
    return GroundSourceResult(
        candidates=[],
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


class FakeSource:
    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.calls = 0

    async def get_candidates(self, latitude, longitude, radius_km):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.result


@pytest.mark.parametrize(
    "live_error",
    [
        OverpassTimeoutError(),
        OverpassRateLimitError(),
        OverpassUpstreamError(),
        OverpassUnavailableError(),
        OverpassTimeoutError(),
    ],
)
def test_recognised_transient_failures_fall_back(live_error):
    live = FakeSource(error=live_error)
    curated = FakeSource(result=source_result("curated"))
    selector = GroundSourceSelector(live, curated)

    result = asyncio.run(selector.get_candidates(23.0, 77.0, 8.0))

    assert result.source.kind == "curated"
    assert live.calls == 1
    assert curated.calls == 1


def test_empty_successful_live_response_does_not_fall_back():
    live = FakeSource(result=source_result("live_osm"))
    curated = FakeSource(result=source_result("curated"))
    selector = GroundSourceSelector(live, curated)

    result = asyncio.run(selector.get_candidates(23.0, 77.0, 8.0))

    assert result.source.kind == "live_osm"
    assert live.calls == 1
    assert curated.calls == 0


def test_bad_response_does_not_fall_back():
    live = FakeSource(error=OverpassBadResponseError())
    curated = FakeSource(result=source_result("curated"))
    selector = GroundSourceSelector(live, curated)

    with pytest.raises(OverpassBadResponseError):
        asyncio.run(selector.get_candidates(23.0, 77.0, 8.0))

    assert curated.calls == 0


def test_programming_error_does_not_fall_back():
    live = FakeSource(error=RuntimeError("bug"))
    curated = FakeSource(result=source_result("curated"))
    selector = GroundSourceSelector(live, curated)

    with pytest.raises(RuntimeError, match="bug"):
        asyncio.run(selector.get_candidates(23.0, 77.0, 8.0))

    assert curated.calls == 0


def test_both_sources_failing_preserves_live_error():
    live = FakeSource(error=OverpassTimeoutError())
    curated = FakeSource(error=CuratedGroundUnavailableError())
    selector = GroundSourceSelector(live, curated)

    with pytest.raises(OverpassTimeoutError):
        asyncio.run(selector.get_candidates(23.0, 77.0, 8.0))

    assert live.calls == 1
    assert curated.calls == 1
