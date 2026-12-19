"""Shared objects handed to the route functions (FastAPI "dependencies").

Both are created once and reused. That means the API key is read when the
server first needs it: restart the server after changing your .env file.
Tests replace these with fakes via `app.dependency_overrides`.
"""

from functools import lru_cache

from .config import Settings, load_settings
from .services.cpcb_client import CpcbClient
from .services.open_meteo_client import OpenMeteoClient


@lru_cache
def get_settings() -> Settings:
    return load_settings()


@lru_cache
def get_cpcb_client() -> CpcbClient:
    # One client for the whole app so its in-memory cache is shared.
    return CpcbClient(get_settings())


@lru_cache
def get_open_meteo_client() -> OpenMeteoClient:
    return OpenMeteoClient(get_settings())
