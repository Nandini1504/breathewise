"""Tests for retries, timeouts, the retry caps, and failed pagination.

Everything here uses the in-memory fake server from helpers.py: no network,
no real key, and no real waiting (sleep is faked).
"""

import logging

import httpx
import pytest

from app.config import load_settings

from .helpers import (
    QUERY,
    SENTINEL_KEY,
    SleepRecorder,
    call_air,
    make_client,
    ok_page,
    raises,
    row,
    scripted_handler,
)

GOOD_PAGE = [row("Test Station A", "PM10", "93")]


# --------------------------------------------------------------------------
# Request headers
# --------------------------------------------------------------------------

def test_user_agent_header_is_sent():
    seen = {}

    def handler(request):
        seen["user_agent"] = request.headers.get("user-agent")
        return ok_page(GOOD_PAGE)

    response = call_air(make_client(handler), **QUERY)

    assert response.status_code == 200
    assert seen["user_agent"] == "BreatheWise/1.0"


# --------------------------------------------------------------------------
# Retry success
# --------------------------------------------------------------------------

def test_timeout_then_success_is_retried():
    handler = scripted_handler(raises(httpx.ReadTimeout), ok_page(GOOD_PAGE))
    response = call_air(make_client(handler), **QUERY)

    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert len(handler.calls) == 2


def test_connection_error_then_success_is_retried():
    handler = scripted_handler(raises(httpx.ConnectError), ok_page(GOOD_PAGE))
    response = call_air(make_client(handler), **QUERY)

    assert response.status_code == 200
    assert len(handler.calls) == 2


@pytest.mark.parametrize("status", [502, 503, 504])
def test_transient_http_status_is_retried(status):
    handler = scripted_handler(httpx.Response(status), ok_page(GOOD_PAGE))
    response = call_air(make_client(handler), **QUERY)

    assert response.status_code == 200
    assert len(handler.calls) == 2


def test_success_after_two_retries_uses_all_three_attempts():
    handler = scripted_handler(
        httpx.Response(503), raises(httpx.ReadTimeout), ok_page(GOOD_PAGE)
    )
    body = call_air(make_client(handler), **QUERY).json()

    assert body["status"] == "ok"
    assert len(handler.calls) == 3
    # A recovered download is complete: no truncation flag, and the coverage
    # note still refuses to claim verified Pan-India coverage.
    assert body["coverage"]["possibly_truncated"] is False
    assert "NOT been verified" in body["coverage"]["note"]


def test_retries_pause_between_attempts_and_back_off():
    sleeper = SleepRecorder()
    handler = scripted_handler(httpx.Response(503), httpx.Response(503), ok_page(GOOD_PAGE))
    client = make_client(handler, sleep=sleeper, retry_backoff_seconds=1.0)
    call_air(client, **QUERY)

    assert len(sleeper.delays) == 2
    assert 0.7 <= sleeper.delays[0] <= 1.3  # about 1 s (with jitter)
    assert 1.5 <= sleeper.delays[1] <= 2.5  # about 2 s: it doubles


# --------------------------------------------------------------------------
# Retry exhaustion
# --------------------------------------------------------------------------

def test_503_every_time_gives_502_after_exactly_three_attempts():
    handler = scripted_handler(httpx.Response(503))
    response = call_air(make_client(handler), **QUERY)

    assert len(handler.calls) == 3
    assert response.status_code == 502
    error = response.json()["error"]
    assert error["code"] == "upstream_error"
    assert "503" in error["message"] and "3 attempts" in error["message"]


def test_timeout_every_time_gives_504_after_exactly_three_attempts():
    handler = scripted_handler(raises(httpx.ReadTimeout))
    response = call_air(make_client(handler), **QUERY)

    assert len(handler.calls) == 3
    assert response.status_code == 504
    assert response.json()["error"]["code"] == "upstream_timeout"
    assert "3 attempts" in response.json()["error"]["message"]


def test_connection_error_every_time_gives_502_after_three_attempts():
    handler = scripted_handler(raises(httpx.ConnectError))
    response = call_air(make_client(handler), **QUERY)

    assert len(handler.calls) == 3
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "upstream_error"


def test_attempts_are_configurable():
    handler = scripted_handler(httpx.Response(503))
    call_air(make_client(handler, max_attempts=1), **QUERY)  # 1 = no retries
    assert len(handler.calls) == 1


# --------------------------------------------------------------------------
# Failures that must NOT be retried
# --------------------------------------------------------------------------

@pytest.mark.parametrize(
    "response, code",
    [
        (httpx.Response(401), "upstream_rejected_key"),
        (httpx.Response(403), "upstream_rejected_key"),
        (httpx.Response(429), "upstream_rate_limited"),
        (httpx.Response(404), "upstream_error"),
        (httpx.Response(400), "upstream_error"),
        (httpx.Response(500), "upstream_error"),
        (httpx.Response(200, text="<html>not json</html>"), "upstream_bad_response"),
        (httpx.Response(200, json={"status": "error"}), "upstream_bad_response"),
    ],
)
def test_non_transient_failures_make_exactly_one_call(response, code):
    handler = scripted_handler(response)
    result = call_air(make_client(handler), **QUERY)

    assert len(handler.calls) == 1
    assert result.json()["error"]["code"] == code


# --------------------------------------------------------------------------
# Download-wide caps: total retries and time budget
# --------------------------------------------------------------------------

def test_total_retry_cap_applies_across_pages():
    """Page 1 uses up the whole retry allowance, so page 2 gets no retry."""
    page_1 = [row("Test Station A", "PM10", "93"), row("Test Station A", "PM2.5", "60")]
    state = {"page_1_failures": 0}

    def handler(request):
        handler.calls.append(1)
        if int(request.url.params["offset"]) == 0:
            if state["page_1_failures"] < 2:
                state["page_1_failures"] += 1
                return httpx.Response(503)
            return ok_page(page_1, total=4)
        return httpx.Response(503)  # page 2 always fails

    handler.calls = []
    client = make_client(handler, page_size=2, max_total_retries=2)
    response = call_air(client, **QUERY)

    # page 1: 3 attempts (2 retries = the whole allowance); page 2: 1 attempt.
    assert len(handler.calls) == 4
    assert response.status_code == 502


def test_time_budget_stops_retrying():
    """Each call 'takes' 40 s on a fake clock; the 60 s budget allows 2 attempts."""
    now = {"t": 0.0}

    def slow_failure(request):
        now["t"] += 40.0
        return httpx.Response(503)

    handler = scripted_handler(slow_failure)
    client = make_client(handler, clock=lambda: now["t"], total_budget_seconds=60.0)
    response = call_air(client, **QUERY)

    assert len(handler.calls) == 2  # not 3: the budget ran out
    assert response.status_code == 502


def test_exhausted_budget_before_a_page_gives_504():
    """If the budget is already spent when the next page is due, stop with 504."""
    now = {"t": 0.0}
    records = [row("Test Station A", p, "50") for p in ("PM10", "PM2.5", "NO2", "SO2")]

    def handler(request):
        handler.calls.append(1)
        now["t"] += 70.0  # the first (successful) page already used the budget
        offset = int(request.url.params["offset"])
        return ok_page(records[offset : offset + 2], total=4)

    handler.calls = []
    client = make_client(handler, page_size=2, clock=lambda: now["t"])
    response = call_air(client, **QUERY)

    assert len(handler.calls) == 1
    assert response.status_code == 504
    assert "time limit" in response.json()["error"]["message"]


# --------------------------------------------------------------------------
# Pagination failure after earlier pages succeeded: error only, no partial data
# --------------------------------------------------------------------------

def _two_page_server(page_2_step):
    """Page 1 succeeds; page 2 behaves like `page_2_step`."""
    records = [row("Test Station A", p, "50") for p in ("PM10", "PM2.5", "NO2", "SO2")]

    def handler(request):
        handler.calls.append(int(request.url.params["offset"]))
        if int(request.url.params["offset"]) == 0:
            return ok_page(records[:2], total=4)
        return page_2_step(request) if callable(page_2_step) else page_2_step

    handler.calls = []
    return handler


def test_page_two_failure_returns_an_error_not_partial_data():
    handler = _two_page_server(httpx.Response(503))
    response = call_air(make_client(handler, page_size=2), **QUERY)

    assert response.status_code == 502
    body = response.json()
    assert set(body) == {"error"}  # no station, pollutants or coverage at all
    assert handler.calls == [0, 2, 2, 2]  # page 1 once; page 2 (offset 2) three times


def test_page_two_timeout_returns_504():
    handler = _two_page_server(raises(httpx.ReadTimeout))
    response = call_air(make_client(handler, page_size=2), **QUERY)

    assert response.status_code == 504
    assert set(response.json()) == {"error"}


def test_failed_download_is_not_cached():
    """After a failed download, the next request must fetch again (not reuse)."""
    handler = _two_page_server(httpx.Response(503))
    client = make_client(handler, page_size=2, cache_ttl_seconds=60)

    assert call_air(client, **QUERY).status_code == 502
    calls_after_first = len(handler.calls)
    assert call_air(client, **QUERY).status_code == 502
    assert len(handler.calls) > calls_after_first  # it really tried again


def test_failure_does_not_cache_but_a_later_success_does():
    records = [row("Test Station A", p, "50") for p in ("PM10", "PM2.5")]
    state = {"fail": True}

    def handler(request):
        handler.calls.append(1)
        if state["fail"]:
            return httpx.Response(503)
        return ok_page(records, total=2)

    handler.calls = []
    client = make_client(handler, page_size=2, cache_ttl_seconds=60)

    assert call_air(client, **QUERY).status_code == 502
    state["fail"] = False
    assert call_air(client, **QUERY).status_code == 200
    calls_after_success = len(handler.calls)
    assert call_air(client, **QUERY).status_code == 200  # served from cache
    assert len(handler.calls) == calls_after_success


def test_cache_hit_makes_no_requests_and_no_retries():
    handler = scripted_handler(ok_page(GOOD_PAGE))
    client = make_client(handler, cache_ttl_seconds=900)

    call_air(client, **QUERY)
    first = len(handler.calls)
    call_air(client, **QUERY)
    assert len(handler.calls) == first


def test_page_cap_is_still_marked_incomplete():
    records = [row("Test Station A", p, "50") for p in ("PM10", "PM2.5", "NO2", "SO2", "CO")]

    def handler(request):
        offset = int(request.url.params["offset"])
        return ok_page(records[offset : offset + 2], total=5)

    body = call_air(make_client(handler, page_size=2, max_pages=2), **QUERY).json()
    assert body["coverage"]["possibly_truncated"] is True
    assert "NOT been verified" in body["coverage"]["note"]


def test_truncated_result_is_not_cached():
    """A page-cap (truncated) download must be fetched again, not reused."""
    records = [row("Test Station A", p, "50") for p in ("PM10", "PM2.5", "NO2", "SO2", "CO")]

    def handler(request):
        handler.calls.append(1)
        offset = int(request.url.params["offset"])
        return ok_page(records[offset : offset + 2], total=5)

    handler.calls = []
    client = make_client(handler, page_size=2, max_pages=2, cache_ttl_seconds=900)

    first = call_air(client, **QUERY).json()
    calls_after_first = len(handler.calls)
    second = call_air(client, **QUERY).json()

    assert first["coverage"]["possibly_truncated"] is True
    assert second["coverage"]["possibly_truncated"] is True  # still marked incomplete
    assert calls_after_first == 2
    assert len(handler.calls) == 4  # the second request downloaded again


def test_complete_result_is_still_cached_with_the_cache_enabled():
    """Counterpart: a complete multi-page download IS reused."""
    records = [row("Test Station A", p, "50") for p in ("PM10", "PM2.5", "NO2", "SO2")]

    def handler(request):
        handler.calls.append(1)
        offset = int(request.url.params["offset"])
        return ok_page(records[offset : offset + 2], total=4)

    handler.calls = []
    client = make_client(handler, page_size=2, cache_ttl_seconds=900)

    first = call_air(client, **QUERY).json()
    calls_after_first = len(handler.calls)
    call_air(client, **QUERY)

    assert first["coverage"]["possibly_truncated"] is False
    assert len(handler.calls) == calls_after_first  # second request used the cache


# --------------------------------------------------------------------------
# The API key never leaks through retries or failures
# --------------------------------------------------------------------------

def test_key_never_appears_after_retries_and_failed_pagination(caplog):
    caplog.set_level(logging.DEBUG)

    def leaky_connect(request):
        raise httpx.ConnectError(f"cannot connect to {request.url}", request=request)

    def leaky_timeout(request):
        raise httpx.ReadTimeout(f"timed out calling {request.url}", request=request)

    def leaky_503(request):
        return httpx.Response(503, text=f"unavailable: {request.url}")

    responses = [
        call_air(make_client(scripted_handler(leaky_connect)), **QUERY),
        call_air(make_client(scripted_handler(leaky_timeout)), **QUERY),
        call_air(make_client(scripted_handler(leaky_503)), **QUERY),
        call_air(make_client(_two_page_server(leaky_503), page_size=2), **QUERY),
        call_air(make_client(scripted_handler(leaky_503, ok_page(GOOD_PAGE))), **QUERY),
    ]

    assert [r.status_code for r in responses] == [502, 504, 502, 502, 200]
    for response in responses:
        assert SENTINEL_KEY not in response.text
    assert SENTINEL_KEY not in caplog.text
    assert "api-key" not in caplog.text
    assert "retrying" in caplog.text  # retries are logged, with counts only


# --------------------------------------------------------------------------
# Settings from the environment
# --------------------------------------------------------------------------

_ENV_NAMES = (
    "CPCB_TIMEOUT_SECONDS",
    "CPCB_CONNECT_TIMEOUT_SECONDS",
    "CPCB_MAX_RETRIES",
    "CPCB_MAX_TOTAL_RETRIES",
    "CPCB_TOTAL_BUDGET_SECONDS",
    "CPCB_RETRY_BACKOFF_SECONDS",
    "CPCB_CACHE_TTL_SECONDS",
    "OPEN_METEO_FALLBACK_ENABLED",
    "OPEN_METEO_TIMEOUT_SECONDS",
    "OPEN_METEO_CACHE_TTL_SECONDS",
    "OPEN_METEO_CACHE_MAX_ENTRIES",
    "CURATED_GROUND_DATASET_PATH",
)


@pytest.fixture
def clean_env(monkeypatch):
    for name in _ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_default_settings(clean_env):
    settings = load_settings()

    assert settings.timeout_seconds == 30.0  # read timeout
    assert settings.connect_timeout_seconds == 10.0
    assert settings.max_attempts == 3  # first try + 2 retries
    assert settings.max_total_retries == 6
    assert settings.total_budget_seconds == 60.0
    assert settings.cache_ttl_seconds == 900  # the 15-minute cache
    assert settings.open_meteo_fallback_enabled is True
    assert settings.open_meteo_timeout_seconds == 5.0
    assert settings.open_meteo_cache_ttl_seconds == 900
    assert settings.open_meteo_cache_max_entries == 128
    assert settings.curated_ground_dataset_path is None


def test_settings_can_be_overridden(clean_env):
    clean_env.setenv("CPCB_TIMEOUT_SECONDS", "45")
    clean_env.setenv("CPCB_CONNECT_TIMEOUT_SECONDS", "5.5")
    clean_env.setenv("CPCB_MAX_RETRIES", "1")
    clean_env.setenv("CPCB_MAX_TOTAL_RETRIES", "3")
    clean_env.setenv("CPCB_TOTAL_BUDGET_SECONDS", "90")
    clean_env.setenv("OPEN_METEO_FALLBACK_ENABLED", "false")
    clean_env.setenv("OPEN_METEO_TIMEOUT_SECONDS", "2.5")
    clean_env.setenv("OPEN_METEO_CACHE_TTL_SECONDS", "300")
    clean_env.setenv("OPEN_METEO_CACHE_MAX_ENTRIES", "32")
    clean_env.setenv(
        "CURATED_GROUND_DATASET_PATH",
        "/tmp/curated-grounds.json",
    )
    settings = load_settings()

    assert settings.timeout_seconds == 45.0
    assert settings.connect_timeout_seconds == 5.5
    assert settings.max_attempts == 2
    assert settings.max_total_retries == 3
    assert settings.total_budget_seconds == 90.0
    assert settings.open_meteo_fallback_enabled is False
    assert settings.open_meteo_timeout_seconds == 2.5
    assert settings.open_meteo_cache_ttl_seconds == 300
    assert settings.open_meteo_cache_max_entries == 32
    assert settings.curated_ground_dataset_path == "/tmp/curated-grounds.json"


@pytest.mark.parametrize("bad", ["abc", "0", "-5", "nan", "inf"])
def test_bad_timeout_values_fall_back_to_defaults(clean_env, bad):
    clean_env.setenv("CPCB_TIMEOUT_SECONDS", bad)
    clean_env.setenv("CPCB_CONNECT_TIMEOUT_SECONDS", bad)
    clean_env.setenv("CPCB_TOTAL_BUDGET_SECONDS", bad)
    clean_env.setenv("OPEN_METEO_TIMEOUT_SECONDS", bad)
    settings = load_settings()

    assert settings.timeout_seconds == 30.0
    assert settings.connect_timeout_seconds == 10.0
    assert settings.total_budget_seconds == 60.0
    assert settings.open_meteo_timeout_seconds == 5.0


def test_bad_retry_values_fall_back_to_defaults(clean_env):
    clean_env.setenv("CPCB_MAX_RETRIES", "-1")
    clean_env.setenv("CPCB_MAX_TOTAL_RETRIES", "lots")
    settings = load_settings()

    assert settings.max_attempts == 3
    assert settings.max_total_retries == 6
