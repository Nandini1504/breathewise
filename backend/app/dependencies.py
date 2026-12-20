"""Shared objects handed to the route functions (FastAPI "dependencies").

Both are created once and reused. That means the API key is read when the
server first needs it: restart the server after changing your .env file.
Tests replace these with fakes via `app.dependency_overrides`.
"""

from functools import lru_cache

from .config import Settings, load_settings
from .services.cpcb_client import CpcbClient
from .services.open_meteo_client import OpenMeteoClient
from .services.overpass_client import OverpassClient
from .services.overpass_ground_source import OverpassGroundSource
from .services.curated_ground_source import CuratedGroundSource
from .services.ground_comparison_service import GroundComparisonService
from .services.ground_source_selector import GroundSourceSelector
from .services.dynamodb_service import DynamoDBService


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


@lru_cache
def get_overpass_client() -> OverpassClient:
    return OverpassClient(get_settings())


@lru_cache
def get_ground_source() -> GroundSourceSelector:
    settings = get_settings()
    return GroundSourceSelector(
        live_source=OverpassGroundSource(get_overpass_client()),
        curated_source=CuratedGroundSource(
            settings.curated_ground_dataset_path
        ),
    )


@lru_cache
def get_ground_comparison_service() -> GroundComparisonService:
    return GroundComparisonService(
        ground_source=get_ground_source(),
        cpcb_client=get_cpcb_client(),
        open_meteo_client=get_open_meteo_client(),
        settings=get_settings(),
    )


@lru_cache
def get_dynamodb_service() -> DynamoDBService:
    return DynamoDBService()