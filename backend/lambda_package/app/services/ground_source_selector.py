"""Select live Overpass data first and curated data on transient failures."""

from ..errors import (
    CuratedGroundUnavailableError,
    OverpassRateLimitError,
    OverpassTimeoutError,
    OverpassUnavailableError,
    OverpassUpstreamError,
)
from .ground_source import GroundDataSource, GroundSourceResult

TRANSIENT_OVERPASS_ERRORS = (
    OverpassTimeoutError,
    OverpassRateLimitError,
    OverpassUnavailableError,
    OverpassUpstreamError,
)


class GroundSourceSelector:
    """Try live OSM first; fall back only for recognised transient failures."""

    def __init__(
        self,
        live_source: GroundDataSource,
        curated_source: GroundDataSource,
    ) -> None:
        self._live_source = live_source
        self._curated_source = curated_source

    async def get_candidates(
        self,
        latitude: float,
        longitude: float,
        radius_km: float,
    ) -> GroundSourceResult:
        try:
            return await self._live_source.get_candidates(
                latitude, longitude, radius_km
            )
        except TRANSIENT_OVERPASS_ERRORS as live_error:
            try:
                return await self._curated_source.get_candidates(
                    latitude, longitude, radius_km
                )
            except CuratedGroundUnavailableError:
                raise live_error from None
