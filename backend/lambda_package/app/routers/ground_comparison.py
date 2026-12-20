"""GET /grounds/compare - compare nearby grounds without endpoint chaining."""

from fastapi import APIRouter, Depends, HTTPException, Query

from ..config import Settings
from ..dependencies import get_ground_comparison_service, get_settings
from ..schemas import ErrorResponse, GroundComparisonResponse
from ..services.comparison_weights import SUPPORTED_SPORTS
from ..services.ground_comparison_service import GroundComparisonService
from ..services.ground_service import normalize_sport


router = APIRouter(prefix="/grounds", tags=["grounds"])


@router.get(
    "/compare",
    response_model=GroundComparisonResponse,
    summary="Compare nearby sports grounds",
    responses={
        422: {"model": ErrorResponse, "description": "Invalid comparison query"},
        502: {"model": ErrorResponse, "description": "Upstream error"},
        503: {"model": ErrorResponse, "description": "Upstream unavailable"},
        504: {"model": ErrorResponse, "description": "Upstream timeout"},
    },
)
async def compare_grounds(
    latitude: float = Query(..., ge=-90, le=90),
    longitude: float = Query(..., ge=-180, le=180),
    radius_km: float | None = Query(None, gt=0),
    sport: str = Query(...),
    max_station_distance_km: float = Query(25.0, gt=0, le=100),
    limit: int | None = Query(None, gt=0),
    service: GroundComparisonService = Depends(get_ground_comparison_service),
    settings: Settings = Depends(get_settings),
) -> GroundComparisonResponse:
    """Compare grounds using CPCB observations and Open-Meteo US AQI."""
    normalized = normalize_sport(sport)
    if normalized not in SUPPORTED_SPORTS:
        raise HTTPException(
            status_code=422,
            detail=[
                {
                    "type": "enum",
                    "loc": ["query", "sport"],
                    "msg": "Unsupported sport",
                    "input": sport,
                }
            ],
        )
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
    if limit is None:
        limit = settings.ground_max_results
    if limit > settings.ground_max_results:
        raise HTTPException(
            status_code=422,
            detail=[
                {
                    "type": "less_than_equal",
                    "loc": ["query", "limit"],
                    "msg": (
                        f"Input should be less than or equal to "
                        f"{settings.ground_max_results}"
                    ),
                    "input": limit,
                }
            ],
        )
    return await service.compare(
        latitude=latitude,
        longitude=longitude,
        radius_km=radius_km,
        sport=normalized,
        max_station_distance_km=max_station_distance_km,
        limit=limit,
    )
