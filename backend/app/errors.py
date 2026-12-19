"""Errors the API can raise, each with an HTTP status and a safe message.

IMPORTANT: the messages here are sent to API callers. Never put the API key,
a full upstream URL (it contains the key as a query parameter) or raw
upstream error text into them.
"""


class BackendError(Exception):
    """Base class. `main.py` turns these into a JSON error response."""

    status_code: int = 500
    code: str = "internal_error"
    default_message: str = "Something went wrong on the server."

    def __init__(self, message: str | None = None) -> None:
        self.message = message or self.default_message
        super().__init__(self.message)


class ApiKeyMissingError(BackendError):
    status_code = 503
    code = "api_key_not_configured"
    default_message = (
        "The server has no data.gov.in API key. Set the DATA_GOV_IN_API_KEY "
        "environment variable and restart the backend."
    )


class UpstreamAuthError(BackendError):
    status_code = 502
    code = "upstream_rejected_key"
    default_message = (
        "data.gov.in rejected the configured API key. Check that "
        "DATA_GOV_IN_API_KEY is correct and still valid."
    )


class UpstreamRateLimitError(BackendError):
    status_code = 503
    code = "upstream_rate_limited"
    default_message = "data.gov.in is rate-limiting requests. Please try again later."


class UpstreamTimeoutError(BackendError):
    status_code = 504
    code = "upstream_timeout"
    default_message = "data.gov.in did not respond in time. Please try again."


class UpstreamError(BackendError):
    status_code = 502
    code = "upstream_error"
    default_message = "data.gov.in could not be reached or returned an error."


class UpstreamBadResponseError(BackendError):
    status_code = 502
    code = "upstream_bad_response"
    default_message = "data.gov.in returned a response in an unexpected format."


class OverpassTimeoutError(BackendError):
    status_code = 504
    code = "overpass_timeout"
    default_message = "Overpass did not respond in time. Please try again."


class OverpassRateLimitError(BackendError):
    status_code = 503
    code = "overpass_rate_limited"
    default_message = "Overpass is rate-limiting requests. Please try again later."


class OverpassUnavailableError(BackendError):
    status_code = 503
    code = "overpass_unavailable"
    default_message = "Overpass is temporarily unavailable. Please try again later."


class OverpassUpstreamError(BackendError):
    status_code = 502
    code = "overpass_error"
    default_message = "Overpass could not be reached or returned an error."


class OverpassBadResponseError(BackendError):
    status_code = 502
    code = "overpass_bad_response"
    default_message = "Overpass returned a response in an unexpected format."


class CuratedGroundUnavailableError(BackendError):
    status_code = 503
    code = "curated_ground_unavailable"
    default_message = "The curated ground dataset is unavailable."
