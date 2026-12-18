"""HTTP client for the data.gov.in CPCB real-time air-quality dataset.

This module ONLY talks to the network and returns raw records. Turning those
records into something useful happens in `cpcb_parser.py`.

What it handles:
  * missing API key        -> ApiKeyMissingError
  * timeouts               -> UpstreamTimeoutError   (retried)
  * connection/transport   -> UpstreamError          (retried)
  * HTTP 502 / 503 / 504   -> UpstreamError          (retried)
  * 401/403                -> UpstreamAuthError      (NEVER retried)
  * 429                    -> UpstreamRateLimitError (NEVER retried)
  * other HTTP errors, bad JSON, unexpected shape -> Upstream*Error (NOT retried)
  * paging through all records (with a safety cap)
  * a small in-memory cache, because the dataset only updates hourly

RELIABILITY RULES (see also README):
  * Each page gets `max_attempts` tries (default 3 = first try + 2 retries),
    with a short, growing pause between them.
  * A download-wide cap (`max_total_retries`, default 6) and a time budget
    (`total_budget_seconds`, default 60) stop a flaky API from making one
    request run for minutes.
  * ALL-OR-NOTHING: if any page still fails after its retries, the whole
    download fails with a safe error. Partial data is never returned and never
    cached, so an incomplete download cannot be mistaken for a complete one.
  * Only a COMPLETE download is cached (not one with possibly_truncated=True).

SECURITY NOTES (read before editing!):
  * data.gov.in wants the key as the `api-key` query parameter, so every
    request URL contains the secret. Therefore we never log URLs, and we never
    copy `str(exception)` into error messages (httpx exceptions can contain
    the URL). Errors are re-raised with `from None` so the original exception
    does not appear in chained tracebacks either. Log lines for retries only
    contain a short fixed description ("timed out", "HTTP status 503") and
    counts.
  * httpx logs request URLs at INFO level, so we pin its loggers to WARNING.
"""

import asyncio
import logging
import random
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Awaitable, Callable

import httpx

from ..config import Settings
from ..errors import (
    ApiKeyMissingError,
    UpstreamAuthError,
    UpstreamBadResponseError,
    UpstreamError,
    UpstreamRateLimitError,
    UpstreamTimeoutError,
)

logger = logging.getLogger(__name__)

# Stop httpx/httpcore from ever logging URLs (which contain the API key).
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

# HTTP statuses that usually mean "try again in a moment".
RETRYABLE_STATUS_CODES = frozenset({502, 503, 504})

# Longest pause between two attempts, however many retries are configured.
_MAX_BACKOFF_SECONDS = 5.0


@dataclass
class RawFetchResult:
    """What one full download from data.gov.in looked like."""

    records: list[dict]
    pages_fetched: int
    total_reported: int | None  # the dataset's own "total", if it gave one
    possibly_truncated: bool  # True if we may NOT have got every record
    retrieved_at: datetime  # UTC time of the download


def _to_int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class _RetryableFailure(Exception):
    """Internal signal: this attempt failed in a way that is worth retrying.

    `description` is a short, fixed, key-free phrase used in logs and in the
    final error message. The original exception is deliberately NOT stored.
    """

    def __init__(self, description: str, *, is_timeout: bool) -> None:
        super().__init__(description)
        self.description = description
        self.is_timeout = is_timeout

    def to_error(self, attempts: int):
        """The safe error to raise once we stop retrying."""
        tries = f"gave up after {attempts} attempt{'s' if attempts != 1 else ''}"
        if self.is_timeout:
            return UpstreamTimeoutError(f"data.gov.in did not respond in time ({tries}).")
        return UpstreamError(f"data.gov.in {self.description} ({tries}).")


class _DownloadBudget:
    """Tracks the time and retries left for ONE multi-page download."""

    def __init__(self, settings: Settings, clock: Callable[[], float]) -> None:
        self._clock = clock
        self._deadline = clock() + settings.total_budget_seconds
        self.max_total_retries = settings.max_total_retries
        self.retries_used = 0

    def remaining_seconds(self) -> float:
        return max(0.0, self._deadline - self._clock())


class CpcbClient:
    """Downloads (and briefly caches) the CPCB real-time records."""

    def __init__(
        self,
        settings: Settings,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._settings = settings
        self._transport = transport  # tests pass a fake transport here
        self._sleep = sleep  # tests pass a fake so they do not really wait
        self._clock = clock  # tests pass a fake clock to test the time budget
        self._cache: RawFetchResult | None = None
        self._cache_stored_at = 0.0
        self._lock = asyncio.Lock()  # stops many requests refreshing at once

    # ------------------------------------------------------------------ public

    async def get_records(self) -> RawFetchResult:
        """Return the records, from cache if they are recent enough."""
        if self._cache_is_fresh():
            return self._cache  # type: ignore[return-value]

        async with self._lock:
            # Someone else may have refreshed while we waited for the lock.
            if self._cache_is_fresh():
                return self._cache  # type: ignore[return-value]

            result = await self._download_all()

            # Cache COMPLETE downloads only. A truncated result (page cap
            # reached, or fewer rows than the dataset's reported total) is
            # returned to this caller with its warnings, but never reused, so
            # the next request tries to download everything again.
            if self._settings.cache_ttl_seconds > 0 and not result.possibly_truncated:
                self._cache = result
                self._cache_stored_at = time.monotonic()
            return result

    # ----------------------------------------------------------------- private

    def _cache_is_fresh(self) -> bool:
        ttl = self._settings.cache_ttl_seconds
        if ttl <= 0 or self._cache is None:
            return False
        return (time.monotonic() - self._cache_stored_at) < ttl

    async def _download_all(self) -> RawFetchResult:
        """Fetch page after page until we have everything (or hit the cap)."""
        if not self._settings.has_api_key:
            raise ApiKeyMissingError()

        settings = self._settings
        records: list[dict] = []
        total_reported: int | None = None
        pages = 0
        offset = 0
        truncated = False

        budget = _DownloadBudget(settings, self._clock)

        async with httpx.AsyncClient(
            timeout=self._timeout(settings.timeout_seconds),
            transport=self._transport,
            headers={"User-Agent": "BreatheWise/1.0"},
        ) as http:
            while True:
                payload = await self._fetch_page(http, offset, budget)
                pages += 1

                page_records = payload["records"]
                records.extend(item for item in page_records if isinstance(item, dict))

                if total_reported is None:
                    total_reported = _to_int(payload.get("total"))

                offset += len(page_records)

                if not page_records:
                    break  # an empty page means we are done
                if total_reported is not None:
                    if offset >= total_reported:
                        break
                elif len(page_records) < settings.page_size:
                    break  # a short page is the last page
                if pages >= settings.max_pages:
                    truncated = True  # stopped by the safety cap, not by running out
                    break

        if total_reported is not None and offset < total_reported:
            truncated = True

        # Counts only. Never log URLs or parameters (they contain the key).
        logger.info(
            "Downloaded %d CPCB records in %d page(s) with %d retr%s",
            len(records),
            pages,
            budget.retries_used,
            "y" if budget.retries_used == 1 else "ies",
        )

        return RawFetchResult(
            records=records,
            pages_fetched=pages,
            total_reported=total_reported,
            possibly_truncated=truncated,
            retrieved_at=datetime.now(timezone.utc),
        )

    def _timeout(self, limit_seconds: float) -> httpx.Timeout:
        """Timeouts for one request; no phase may outlast `limit_seconds`."""
        settings = self._settings
        read = min(settings.timeout_seconds, limit_seconds)
        return httpx.Timeout(
            connect=min(settings.connect_timeout_seconds, limit_seconds),
            read=read,
            write=read,
            pool=read,
        )

    def _retry_delay(self, attempt: int) -> float:
        """Pause before the next attempt: doubles each time, with some jitter."""
        base = self._settings.retry_backoff_seconds
        if base <= 0:
            return 0.0
        delay = min(base * (2 ** (attempt - 1)), _MAX_BACKOFF_SECONDS)
        return delay * random.uniform(0.75, 1.25)

    async def _fetch_page(
        self, http: httpx.AsyncClient, offset: int, budget: _DownloadBudget
    ) -> dict:
        """Fetch one page, retrying transient failures a bounded number of times.

        Raises a safe BackendError if the page still cannot be fetched.
        """
        settings = self._settings
        attempt = 0

        while True:
            attempt += 1

            remaining = budget.remaining_seconds()
            if remaining <= 0:
                raise UpstreamTimeoutError(
                    "data.gov.in did not finish within the "
                    f"{settings.total_budget_seconds:g}-second download time limit."
                ) from None

            try:
                return await self._fetch_page_once(http, offset, remaining)
            except _RetryableFailure as failure:
                delay = self._retry_delay(attempt)
                can_retry = (
                    attempt < settings.max_attempts
                    and budget.retries_used < budget.max_total_retries
                    and budget.remaining_seconds() > delay
                )
                if not can_retry:
                    # Counts and a fixed description only: never URLs or text
                    # from the original exception.
                    logger.warning(
                        "CPCB request %s; giving up after %d attempt(s).",
                        failure.description,
                        attempt,
                    )
                    raise failure.to_error(attempt) from None

                budget.retries_used += 1
                logger.warning(
                    "CPCB request %s; retrying (attempt %d of %d).",
                    failure.description,
                    attempt + 1,
                    settings.max_attempts,
                )
                await self._sleep(delay)

    async def _fetch_page_once(
        self, http: httpx.AsyncClient, offset: int, limit_seconds: float
    ) -> dict:
        """ONE attempt. Raises _RetryableFailure for transient problems and a
        final BackendError for everything that must not be retried."""
        settings = self._settings
        url = f"{settings.api_base_url}/{settings.resource_id}"
        params = {
            "api-key": settings.api_key,
            "format": "json",
            "limit": settings.page_size,
            "offset": offset,
        }

        try:
            response = await http.get(
                url, params=params, timeout=self._timeout(limit_seconds)
            )
        except httpx.TimeoutException:
            raise _RetryableFailure("timed out", is_timeout=True) from None
        except httpx.TransportError:
            # DNS, refused connection, dropped connection, proxy problems...
            # The exception text may include the URL, so we do not copy it.
            raise _RetryableFailure("could not be reached", is_timeout=False) from None
        except httpx.HTTPError:
            raise UpstreamError("Could not connect to data.gov.in.") from None
        except Exception:
            raise UpstreamError() from None

        status = response.status_code
        if status in (401, 403):
            raise UpstreamAuthError()  # a wrong key will not fix itself: no retry
        if status == 429:
            raise UpstreamRateLimitError()  # never hammer a rate-limited API
        if status in RETRYABLE_STATUS_CODES:
            raise _RetryableFailure(
                f"returned HTTP status {status}", is_timeout=False
            ) from None
        if status >= 400:
            raise UpstreamError(f"data.gov.in returned HTTP status {status}.")

        try:
            payload = response.json()
        except ValueError:
            raise UpstreamBadResponseError("data.gov.in did not return valid JSON.") from None

        if not isinstance(payload, dict) or not isinstance(payload.get("records"), list):
            raise UpstreamBadResponseError(
                "data.gov.in's response had no 'records' list."
            ) from None

        return payload
