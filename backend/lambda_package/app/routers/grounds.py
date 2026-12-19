"""GET /grounds/nearby - nearby OpenStreetMap sports facilities."""

from fastapi import APIRouter, Depends, HTTPException, Query

from ..config import Settings
from ..dependencies import get_ground_source, get_settings
from ..schemas import ErrorResponse, GroundDiscoveryResponse
from ..services.ground_service import get_nearby_grounds
from ..services.ground_source import GroundDataSource

router = APIRouter(prefix="/grounds", tags=["grounds"])


@router.get(
    "/nearby",
    response_model=GroundDiscoveryResponse,
    summary="Nearby sports grounds and facilities",
    responses={
        502: {"model": ErrorResponse, "description": "Overpass error or bad response"},
        503: {"model": ErrorResponse, "description": "Overpass unavailable or rate-limited"},
        504: {"model": ErrorResponse, "description": "Overpass timed out"},
    },
)
async def nearby_grounds(
    latitude: float = Query(..., ge=-90, le=90),
    longitude: float = Query(..., ge=-180, le=180),
    radius_km: float | None = Query(
        None,
        gt=0,
        description="Search radius in kilometers",
    ),
    sport: str | None = Query(
        None,
        description="Optional normalized sport filter; soccer aliases football",
    ),
    source: GroundDataSource = Depends(get_ground_source),
    settings: Settings = Depends(get_settings),
) -> GroundDiscoveryResponse:
    """Return nearby OSM ground features without inferring sports."""
    if radius_km is None:
        radius_km = settings.ground_default_radius_km
    if radius_km > settings.ground_max_radius_km:
        raise HTTPException(
            status_code=422,
            detail=[
                {
                    "type": "less_than_equal",
                    "loc": ["query", "radius_km"],
                    "msg": (
                        f"Input should be less than or equal to "
                        f"{settings.ground_max_radius_km}"
                    ),
                    "input": radius_km,
                }
            ],
        )
    return await get_nearby_grounds(
        source=source,
        settings=settings,
        latitude=latitude,
        longitude=longitude,
        radius_km=radius_km,
        sport=sport,
    )
