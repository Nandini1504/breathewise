"""GET /health - is the server running?"""

from fastapi import APIRouter, Depends

from .. import __version__
from ..config import Settings
from ..dependencies import get_settings
from ..schemas import HealthResponse
from ..dependencies import get_dynamodb_service
from ..services.dynamodb_service import DynamoDBService

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse, summary="Health check")
async def health(settings: Settings = Depends(get_settings)) -> HealthResponse:
    """Confirms the server is up. Makes NO call to data.gov.in.

    It only reports *whether* an API key is configured (true/false), never
    the key itself.
    """
    return HealthResponse(
        status="ok",
        service="breathewise-backend",
        version=__version__,
        cpcb_api_key_configured=settings.has_api_key,
    )


@router.get("/health/dynamodb", summary="DynamoDB connection check")
async def dynamodb_health(
    db: DynamoDBService = Depends(get_dynamodb_service),
):
    try:
        return db.check_connection()
    except Exception as exc:
        return {
            "connected": False,
            "error": str(exc),
        }