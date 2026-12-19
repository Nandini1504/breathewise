"""HTTP client for the Open-Meteo Air Quality API.

This client returns model estimates only. It never converts or calculates
pollutant values and never labels Open-Meteo data as CPCB station data.
"""

import math
import time
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

import httpx

from ..config import Settings

ATTRIBUTION = (
    "Open-Meteo.com Air Quality API; CAMS data provider; "
    "CC BY 4.0 attribution required."
)


class OpenMeteoUnavailableError(Exception):
    """The fallback provider could not return a usable response."""


@dataclass(frozen=True)
class OpenMeteoResult:
    """One instantaneous Open-Meteo model estimate."""

    values: dict[str, float | None]
    units: dict[str, str | None]
    us_aqi: int | None
    valid_at: datetime
    retrieved_at: datetime
    grid_latitude: float | None
    grid_longitude: float | None
    attribution: str = ATTRIBUTION


def _to_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _to_non_negative_float(value: Any) -> float | None:
    number = _to_float(value)
    if number is None or number < 0:
        return None
    return number


def _to_non_negative_int(value: Any) -> int | None:
    number = _to_non_negative_float(value)
    if number is None or not number.is_integer():
        return None
    return int(number)


def _parse_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None


class OpenMeteoClient:
    """Fetches instantaneous model estimates from Open-Meteo."""

    def __init__(
        self,
        settings: Settings,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._settings = settings
        self._transport = transport
        self._clock = clock
        self._cache: OrderedDict[
            tuple[float, float], tuple[float, OpenMeteoResult]
        ] = OrderedDict()

    def _cache_key(self, latitude: float, longitude: float) -> tuple[float, float]:
        return (round(latitude, 3), round(longitude, 3))

    def _cached_result(
        self, key: tuple[float, float]
    ) -> OpenMeteoResult | None:
        ttl = self._settings.open_meteo_cache_ttl_seconds
        cached = self._cache.get(key)
        if cached is None:
            return None
        stored_at, result = cached
        if ttl <= 0 or self._clock() - stored_at >= ttl:
            self._cache.pop(key, None)
            return None
        self._cache.move_to_end(key)
        return result

    def _store_result(
        self, key: tuple[float, float], result: OpenMeteoResult
    ) -> None:
        max_entries = self._settings.open_meteo_cache_max_entries
        if self._settings.open_meteo_cache_ttl_seconds <= 0 or max_entries <= 0:
            return
        self._cache[key] = (self._clock(), result)
        self._cache.move_to_end(key)
        while len(self._cache) > max_entries:
            self._cache.popitem(last=False)

    async def get_estimate(self, latitude: float, longitude: float) -> OpenMeteoResult:
        cache_key = self._cache_key(latitude, longitude)
        cached = self._cached_result(cache_key)
        if cached is not None:
            return cached

        params = {
            "latitude": latitude,
            "longitude": longitude,
            "current": (
                "pm10,pm2_5,carbon_monoxide,nitrogen_dioxide,"
                "sulphur_dioxide,ozone,us_aqi"
            ),
            "timezone": "GMT",
            "timeformat": "iso8601",
        }

        try:
            async with httpx.AsyncClient(
                timeout=self._settings.open_meteo_timeout_seconds,
                transport=self._transport,
                headers={"User-Agent": "BreatheWise/1.0"},
            ) as http:
                response = await http.get(self._settings.open_meteo_api_url, params=params)
        except httpx.HTTPError:
            raise OpenMeteoUnavailableError() from None
        except Exception:
            raise OpenMeteoUnavailableError() from None

        if response.status_code >= 400:
            raise OpenMeteoUnavailableError()

        try:
            payload = response.json()
            if not isinstance(payload, dict):
                raise OpenMeteoUnavailableError()

            current = payload.get("current")
            units = payload.get("current_units")
            valid_at = _parse_datetime(
                current.get("time") if isinstance(current, dict) else None
            )
            if not isinstance(current, dict) or valid_at is None:
                raise OpenMeteoUnavailableError()

            if not isinstance(units, dict):
                units = {}

            keys = (
                "pm10",
                "pm2_5",
                "carbon_monoxide",
                "nitrogen_dioxide",
                "sulphur_dioxide",
                "ozone",
            )
            values = {
                key: _to_non_negative_float(current.get(key)) for key in keys
            }
            value_units = {
                key: unit if isinstance(unit, str) and unit else None
                for key, unit in ((key, units.get(key)) for key in keys)
            }

            result = OpenMeteoResult(
                values=values,
                units=value_units,
                us_aqi=_to_non_negative_int(current.get("us_aqi")),
                valid_at=valid_at,
                retrieved_at=datetime.now(timezone.utc),
                grid_latitude=_to_float(payload.get("latitude")),
                grid_longitude=_to_float(payload.get("longitude")),
            )
        except OpenMeteoUnavailableError:
            raise
        except Exception:
            raise OpenMeteoUnavailableError() from None

        self._store_result(cache_key, result)
        return result
