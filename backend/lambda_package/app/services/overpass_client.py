"""HTTP client for the public Overpass API."""

import time
from collections import OrderedDict
from typing import Any, Callable

import httpx

from ..config import Settings
from ..errors import (
    OverpassBadResponseError,
    OverpassRateLimitError,
    OverpassTimeoutError,
    OverpassUnavailableError,
    OverpassUpstreamError,
)


def build_overpass_query(
    latitude: float,
    longitude: float,
    radius_km: float,
    query_timeout_seconds: float,
) -> str:
    """Build a query that retrieves all relevant OSM feature types."""
    radius_m = round(radius_km * 1000)
    return (
        f"[out:json][timeout:{round(query_timeout_seconds)}];\n"
        "(\n"
        f'  nwr["leisure"~"^(pitch|track|fitness_station|'
        f'recreation_ground|stadium)$"]'
        f"(around:{radius_m},{latitude},{longitude});\n"
        f'  nwr["sport"]["leisure"~"^(park|playground|sports_centre)$"]'
        f"(around:{radius_m},{latitude},{longitude});\n"
        ");\n"
        "out center tags;"
    )


class OverpassClient:
    """Fetches raw Overpass elements with a small bounded cache."""

    def __init__(
        self,
        settings: Settings,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._settings = settings
        self._transport = transport
        self._clock = clock
        self._cache: OrderedDict[
            tuple[float, float, float], tuple[float, dict[str, Any]]
        ] = OrderedDict()

    def _cache_key(
        self, latitude: float, longitude: float, radius_km: float
    ) -> tuple[float, float, float]:
        return (
            round(latitude, 3),
            round(longitude, 3),
            round(radius_km, 3),
        )

    def _cached_payload(
        self, key: tuple[float, float, float]
    ) -> dict[str, Any] | None:
        ttl = self._settings.overpass_cache_ttl_seconds
        cached = self._cache.get(key)
        if cached is None:
            return None
        stored_at, payload = cached
        if ttl <= 0 or self._clock() - stored_at >= ttl:
            self._cache.pop(key, None)
            return None
        self._cache.move_to_end(key)
        return payload

    def _store_payload(
        self, key: tuple[float, float, float], payload: dict[str, Any]
    ) -> None:
        max_entries = self._settings.overpass_cache_max_entries
        if self._settings.overpass_cache_ttl_seconds <= 0 or max_entries <= 0:
            return
        self._cache[key] = (self._clock(), payload)
        self._cache.move_to_end(key)
        while len(self._cache) > max_entries:
            self._cache.popitem(last=False)

    async def get_elements(
        self, latitude: float, longitude: float, radius_km: float
    ) -> list[dict[str, Any]]:
        cache_key = self._cache_key(latitude, longitude, radius_km)
        cached = self._cached_payload(cache_key)
        if cached is not None:
            return cached["elements"]

        query = build_overpass_query(
            latitude,
            longitude,
            radius_km,
            self._settings.overpass_query_timeout_seconds,
        )

        try:
            async with httpx.AsyncClient(
                timeout=self._settings.overpass_http_timeout_seconds,
                transport=self._transport,
                headers={"User-Agent": "BreatheWise/1.0"},
            ) as http:
                response = await http.post(
                    self._settings.overpass_api_url,
                    data={"data": query},
                )
        except httpx.TimeoutException:
            raise OverpassTimeoutError() from None
        except httpx.HTTPError:
            raise OverpassUpstreamError() from None

        if response.status_code == 429:
            raise OverpassRateLimitError()
        if response.status_code == 503:
            raise OverpassUnavailableError()
        if response.status_code == 504:
            raise OverpassTimeoutError()
        if not 200 <= response.status_code < 300:
            raise OverpassUpstreamError()

        try:
            payload = response.json()
            if not isinstance(payload, dict) or not isinstance(
                payload.get("elements"), list
            ):
                raise OverpassBadResponseError()
            elements = payload["elements"]
            if not all(isinstance(element, dict) for element in elements):
                raise OverpassBadResponseError()
        except OverpassBadResponseError:
            raise
        except Exception:
            raise OverpassBadResponseError() from None

        self._store_payload(cache_key, payload)
        return elements
