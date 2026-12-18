"""GET /health - is the server running?"""

from fastapi import APIRouter, Depends

from .. import __version__
from ..config import Settings
from ..dependencies import get_settings
from ..schemas import HealthResponse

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
