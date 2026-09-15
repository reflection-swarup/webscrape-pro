"""Application exception types.

Every error raised by the scraping stack carries a *safe* public message plus an
optional internal detail. The API layer returns only ``message``; ``detail`` is
written to the logs. This keeps Python stack traces out of HTTP responses
(design document section 11).
"""

from __future__ import annotations


class WebScrapeError(Exception):
    """Base class for all application errors."""

    status_code: int = 500
    code: str = "internal_error"
    message: str = "An unexpected error occurred."

    def __init__(
        self,
        message: str | None = None,
        *,
        detail: str | None = None,
        http_status: int | None = None,
    ) -> None:
        self.message = message or self.message
        self.detail = detail
        # Status returned by the *target site*, when the failure came from one.
        # Distinct from ``status_code``, which is what our own API returns.
        self.http_status = http_status
        super().__init__(self.message)

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message}


class InvalidURLError(WebScrapeError):
    status_code = 400
    code = "invalid_url"
    message = "The submitted URL is not valid."


class BlockedURLError(WebScrapeError):
    """Raised when a URL resolves to a disallowed network target (SSRF guard)."""

    status_code = 400
    code = "blocked_url"
    message = "The submitted URL points to a network location that is not allowed."


class RobotsDisallowedError(WebScrapeError):
    status_code = 403
    code = "robots_disallowed"
    message = "This URL is disallowed by the site's robots.txt for our user agent."


class FetchError(WebScrapeError):
    status_code = 502
    code = "fetch_failed"
    message = "The target page could not be retrieved."


class FetchTimeoutError(FetchError):
    status_code = 504
    code = "fetch_timeout"
    message = "The target site did not respond in time."


class ResponseTooLargeError(FetchError):
    status_code = 413
    code = "response_too_large"
    message = "The target page exceeded the maximum allowed response size."


class RenderError(FetchError):
    code = "render_failed"
    message = "The page could not be rendered in a browser."


class ExtractionError(WebScrapeError):
    status_code = 422
    code = "extraction_failed"
    message = "No data could be extracted with the supplied configuration."


class ConfigurationError(WebScrapeError):
    status_code = 400
    code = "invalid_configuration"
    message = "The extraction configuration is not valid."


class JobNotFoundError(WebScrapeError):
    status_code = 404
    code = "job_not_found"
    message = "Scraping job not found."


class ResourceNotFoundError(WebScrapeError):
    status_code = 404
    code = "not_found"
    message = "Resource not found."


class JobLimitExceededError(WebScrapeError):
    status_code = 400
    code = "limit_exceeded"
    message = "The requested job exceeds the configured resource limits."


class AuthenticationError(WebScrapeError):
    """Raised when a request carries no API key, or an unrecognised one.

    The message deliberately does not distinguish "missing" from "wrong": that
    difference is useful only to someone guessing keys.
    """

    status_code = 401
    code = "unauthorized"
    message = "A valid API key is required. Send it in the X-API-Key header."
