"""Settings for the BreatheWise backend.

All configuration lives here so the rest of the code never touches
`os.environ` directly.

SECURITY: the data.gov.in API key is read from the environment variable
DATA_GOV_IN_API_KEY. It is never hardcoded, never logged and never returned
in an API response. The `api_key` field below is marked `repr=False` so that
printing a Settings object cannot leak it by accident.
"""

import math
import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

# For local development you can keep the key in `backend/.env` (which is
# git-ignored). Real environment variables always win over the .env file.
_ENV_FILE = Path(__file__).resolve().parents[1] / ".env"
load_dotenv(_ENV_FILE)

# Resource ID of the "Real time Air Quality Index from various locations"
# dataset. NOTE: this ID comes from third-party tutorials, not from the
# data.gov.in resource page itself, so please confirm it works with your key.
# It can be overridden with the CPCB_RESOURCE_ID environment variable.
DEFAULT_RESOURCE_ID = "3b01bcb8-0b14-4abf-b6f2-c1bfd384ba69"
DEFAULT_OPEN_METEO_API_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
DEFAULT_OVERPASS_API_URL = "https://overpass-api.de/api/interpreter"

DEFAULT_CORS_ORIGINS = ("http://localhost:5173", "http://127.0.0.1:5173")


@dataclass(frozen=True)
class Settings:
    """Everything configurable about the backend, with safe defaults."""

    # The secret. repr=False => never shown when the object is printed.
    api_key: str | None = field(default=None, repr=False)

    # --- data.gov.in connection -------------------------------------------
    resource_id: str = DEFAULT_RESOURCE_ID
    api_base_url: str = "https://api.data.gov.in/resource"
    page_size: int = 500          # records requested per call
    max_pages: int = 20           # safety cap: at most page_size * max_pages rows
    cache_ttl_seconds: int = 900   # 15 minutes; 0 disables caching

    # --- Open-Meteo fallback -----------------------------------------------
    open_meteo_fallback_enabled: bool = True
    open_meteo_api_url: str = DEFAULT_OPEN_METEO_API_URL
    open_meteo_timeout_seconds: float = 5.0
    open_meteo_cache_ttl_seconds: int = 900
    open_meteo_cache_max_entries: int = 128

    # --- Overpass ground discovery ------------------------------------------
    overpass_api_url: str = DEFAULT_OVERPASS_API_URL
    overpass_http_timeout_seconds: float = 30.0
    overpass_query_timeout_seconds: float = 25.0
    overpass_cache_ttl_seconds: int = 300
    overpass_cache_max_entries: int = 128
    ground_default_radius_km: float = 8.0
    ground_max_radius_km: float = 25.0
    ground_max_results: int = 100
    curated_ground_dataset_path: str | None = None

    # --- timeouts and retries ------------------------------------------------
    # data.gov.in is sometimes slow, so the read timeout is generous while a
    # dead connection still fails quickly.
    timeout_seconds: float = 30.0          # READ timeout per HTTP call
    connect_timeout_seconds: float = 10.0  # time allowed to open a connection
    # Attempts per page, counting the first try (3 = the first try + 2 retries).
    max_attempts: int = 3
    # Retries allowed across the WHOLE download, so a flaky API cannot make
    # every page retry. Failing pages beyond this get no retry.
    max_total_retries: int = 6
    # Hard limit for the whole multi-page download, retries included.
    total_budget_seconds: float = 60.0
    # First pause before a retry; it doubles each time (with a little jitter).
    retry_backoff_seconds: float = 0.5

    # --- data quality rules -----------------------------------------------
    # A reading older than this is still returned, but flagged `is_stale`.
    stale_after_minutes: int = 180
    # A reading older than this is excluded (treated as "no data").
    max_age_minutes: int = 1440

    # --- web server --------------------------------------------------------
    # Browser origins allowed to call this API (the Vite dev server by default).
    cors_origins: tuple[str, ...] = DEFAULT_CORS_ORIGINS

    @property
    def has_api_key(self) -> bool:
        return bool(self.api_key)


def _int_from_env(name: str, default: int) -> int:
    """Read an integer environment variable, falling back to the default."""
    raw = os.environ.get(name, "").strip()
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


def _float_from_env(name: str, default: float, *, minimum: float, allow_equal: bool) -> float:
    """Read a float environment variable.

    Unset, unparsable, non-finite or out-of-range values fall back to the
    default, so a typo can never switch timeouts off or make them negative.
    """
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    if not math.isfinite(value):
        return default
    if value < minimum or (value == minimum and not allow_equal):
        return default
    return value


def _non_negative_int_from_env(name: str, default: int) -> int:
    """Read an integer environment variable that must be 0 or more."""
    value = _int_from_env(name, default)
    return value if value >= 0 else default


def _positive_int_from_env(name: str, default: int) -> int:
    """Read an integer environment variable that must be greater than 0."""
    value = _int_from_env(name, default)
    return value if value > 0 else default


def _bool_from_env(name: str, default: bool) -> bool:
    """Read a boolean environment variable with a conservative fallback."""
    raw = os.environ.get(name, "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    return default


def _csv_from_env(name: str, default: tuple[str, ...]) -> tuple[str, ...]:
    """Read a comma-separated environment variable into a tuple."""
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    return tuple(item.strip() for item in raw.split(",") if item.strip())


def load_settings() -> Settings:
    """Build Settings from environment variables."""
    api_key = os.environ.get("DATA_GOV_IN_API_KEY", "").strip()
    resource_id = os.environ.get("CPCB_RESOURCE_ID", "").strip()

    return Settings(
        api_key=api_key or None,  # empty string counts as "not configured"
        resource_id=resource_id or DEFAULT_RESOURCE_ID,
        cache_ttl_seconds=_int_from_env("CPCB_CACHE_TTL_SECONDS", 900),
        open_meteo_fallback_enabled=_bool_from_env(
            "OPEN_METEO_FALLBACK_ENABLED", True
        ),
        open_meteo_timeout_seconds=_float_from_env(
            "OPEN_METEO_TIMEOUT_SECONDS", 5.0, minimum=0.0, allow_equal=False
        ),
        open_meteo_cache_ttl_seconds=_int_from_env(
            "OPEN_METEO_CACHE_TTL_SECONDS", 900
        ),
        open_meteo_cache_max_entries=_non_negative_int_from_env(
            "OPEN_METEO_CACHE_MAX_ENTRIES", 128
        ),
        overpass_api_url=os.environ.get("OVERPASS_API_URL", "").strip()
        or DEFAULT_OVERPASS_API_URL,
        overpass_http_timeout_seconds=_float_from_env(
            "OVERPASS_HTTP_TIMEOUT_SECONDS",
            30.0,
            minimum=0.0,
            allow_equal=False,
        ),
        overpass_query_timeout_seconds=_float_from_env(
            "OVERPASS_QUERY_TIMEOUT_SECONDS",
            25.0,
            minimum=0.0,
            allow_equal=False,
        ),
        overpass_cache_ttl_seconds=_non_negative_int_from_env(
            "OVERPASS_CACHE_TTL_SECONDS", 300
        ),
        overpass_cache_max_entries=_non_negative_int_from_env(
            "OVERPASS_CACHE_MAX_ENTRIES", 128
        ),
        ground_default_radius_km=_float_from_env(
            "GROUND_DEFAULT_RADIUS_KM",
            8.0,
            minimum=0.0,
            allow_equal=False,
        ),
        ground_max_radius_km=_float_from_env(
            "GROUND_MAX_RADIUS_KM",
            25.0,
            minimum=0.0,
            allow_equal=False,
        ),
        ground_max_results=_positive_int_from_env("GROUND_MAX_RESULTS", 100),
        curated_ground_dataset_path=os.environ.get(
            "CURATED_GROUND_DATASET_PATH", ""
        ).strip()
        or None,
        # Timeouts are in seconds and must be greater than 0.
        timeout_seconds=_float_from_env(
            "CPCB_TIMEOUT_SECONDS", 30.0, minimum=0.0, allow_equal=False
        ),
        connect_timeout_seconds=_float_from_env(
            "CPCB_CONNECT_TIMEOUT_SECONDS", 10.0, minimum=0.0, allow_equal=False
        ),
        total_budget_seconds=_float_from_env(
            "CPCB_TOTAL_BUDGET_SECONDS", 60.0, minimum=0.0, allow_equal=False
        ),
        # CPCB_MAX_RETRIES counts retries per page; attempts = retries + 1.
        max_attempts=_non_negative_int_from_env("CPCB_MAX_RETRIES", 2) + 1,
        max_total_retries=_non_negative_int_from_env("CPCB_MAX_TOTAL_RETRIES", 6),
        retry_backoff_seconds=_float_from_env(
            "CPCB_RETRY_BACKOFF_SECONDS", 0.5, minimum=0.0, allow_equal=True
        ),
        cors_origins=_csv_from_env("CORS_ORIGINS", DEFAULT_CORS_ORIGINS),
    )
