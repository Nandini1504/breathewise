"""Application entry point.

Run it with:   uvicorn app.main:app --reload --port 8000
Interactive API docs appear at http://127.0.0.1:8000/docs
"""

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from . import __version__
from .dependencies import get_settings
from .errors import BackendError
from .routers import air, grounds, health


def create_app() -> FastAPI:
    app = FastAPI(
        title="BreatheWise API",
        version=__version__,
        description=(
            "Early backend for BreatheWise. Serves CPCB station readings from "
            "data.gov.in. It does not calculate an AQI and does not include "
            "model estimates."
        ),
    )

    # Lets the React dev server (http://localhost:5173) call this API from the
    # browser. Change origins with the CORS_ORIGINS environment variable.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(get_settings().cors_origins),
        allow_methods=["GET"],
        allow_headers=["*"],
    )

    @app.exception_handler(BackendError)
    async def handle_backend_error(request: Request, exc: BackendError) -> JSONResponse:
        # One consistent error shape: {"error": {"code": ..., "message": ...}}
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": exc.code, "message": exc.message}},
        )

    app.include_router(health.router)
    app.include_router(air.router)
    app.include_router(grounds.router)
    return app


app = create_app()
