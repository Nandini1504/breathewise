"""GET /air/current - nearest CPCB station readings for a point."""

from fastapi import APIRouter, Depends, Query

from ..config import Settings
from ..dependencies import get_cpcb_client, get_open_meteo_client, get_settings
from ..schemas import AirCurrentResponse, ErrorResponse
from ..services.air_service import get_current_air
from ..services.cpcb_client import CpcbClient
from ..services.open_meteo_client import OpenMeteoClient

router = APIRouter(prefix="/air", tags=["air quality"])

DEFAULT_MAX_DISTANCE_KM = 25.0


@router.get(
    "/current",
    response_model=AirCurrentResponse,
    summary="Latest CPCB station readings near a location",
    responses={
        502: {"model": ErrorResponse, "description": "data.gov.in error or bad response"},
        503: {"model": ErrorResponse, "description": "API key missing or upstream rate-limited"},
        504: {"model": ErrorResponse, "description": "data.gov.in timed out"},
    },
)
async def current_air(
    latitude: float = Query(..., ge=-90, le=90, description="Latitude in decimal degrees"),
    longitude: float = Query(..., ge=-180, le=180, description="Longitude in decimal degrees"),
    max_distance_km: float = Query(
        DEFAULT_MAX_DISTANCE_KM,
        gt=0,
        le=100,
        description="Only consider stations within this many km",
    ),
    client: CpcbClient = Depends(get_cpcb_client),
    open_meteo_client: OpenMeteoClient = Depends(get_open_meteo_client),
    settings: Settings = Depends(get_settings),
) -> AirCurrentResponse:
    """Returns pollutant readings from the nearest CPCB station that has usable data.

    * Values are **station measurements**, never model estimates.
    * **No AQI is calculated** (a single snapshot cannot give an official one).
    * Missing values are `null`, never 0.
    * Check `status`, `is_stale`, `warnings` and `coverage` before showing data.
    """
    return await get_current_air(
        client=client,
        open_meteo_client=open_meteo_client,
        settings=settings,
        latitude=latitude,
        longitude=longitude,
        max_distance_km=max_distance_km,
    )
