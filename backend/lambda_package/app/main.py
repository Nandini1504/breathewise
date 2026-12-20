
"""Application entry point.

Local:
    uvicorn app.main:app --reload --port 8000

AWS Lambda:
    Handler: app.main.handler
"""

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from mangum import Mangum

from . import __version__
from .dependencies import get_settings
from .errors import BackendError
from .routers import air, ground_comparison, grounds, health


def create_app() -> FastAPI:
    app = FastAPI(
        title="BreatheWise API",
        version=__version__,
        description=(
            "Backend for BreatheWise. Serves air-quality station readings "
            "and nearby ground discovery."
        ),
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(get_settings().cors_origins),
        allow_methods=["GET"],
        allow_headers=["*"],
    )

    @app.exception_handler(BackendError)
    async def handle_backend_error(
        request: Request, exc: BackendError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": exc.code, "message": exc.message}},
        )

    app.include_router(health.router)
    app.include_router(air.router)
    app.include_router(grounds.router)
    app.include_router(ground_comparison.router)

    return app


# FastAPI application
app = create_app()

# AWS Lambda handler
handler = Mangum(app)
