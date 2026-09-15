"""SSRF-safe HTTP fetching (HTTPX).

Three properties matter here, all from design document section 12:

*   **The connection goes to an address we verified.** ``validate_target_url``
    resolves the hostname and checks every answer; we then connect to that exact
    IP and pass the original hostname as the TLS SNI name and ``Host`` header.
    Certificate verification still happens against the real hostname, so this is
    safe *and* closes the DNS-rebinding window between validation and connect.
*   **Redirects are followed manually.** HTTPX never follows them itself, so each
    hop is re-validated before another socket is opened. A public URL that
    302s to ``http://169.254.169.254/`` is stopped at the second hop.
*   **Responses are bounded.** The body is streamed and aborted the moment it
    exceeds ``max_response_bytes``, so a multi-gigabyte response cannot exhaust
    worker memory.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlparse, urlunparse

import httpx

from app.core.config import settings
from app.core.errors import (
    BlockedURLError,
    FetchError,
    FetchTimeoutError,
    ResponseTooLargeError,
)
from app.core.logging import get_logger
from app.core.security import SafeURL, validate_target_url

logger = get_logger(__name__)

# Only markup is worth handing to the parser; a PDF or a video is a user error.
PARSEABLE_CONTENT_TYPES = (
    "text/html",
    "application/xhtml+xml",
    "text/xml",
    "application/xml",
    "text/plain",
)

REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})


@dataclass
class FetchResult:
    """One successfully retrieved page."""

    url: str
    status_code: int
    html: str
    content_type: str
    elapsed_seconds: float
    rendered: bool = False
    redirect_chain: list[str] = field(default_factory=list)

    @property
    def bytes_received(self) -> int:
        return len(self.html.encode("utf-8", errors="ignore"))


def _pinned_url(safe: SafeURL, original: str) -> str:
    """Rewrite a URL so it connects to the verified IP, keeping the path intact."""
    parsed = urlparse(original)
    host = f"[{safe.ip}]" if ":" in safe.ip else safe.ip
    netloc = host if safe.port in (80, 443) else f"{host}:{safe.port}"
    return urlunparse(
        (safe.scheme, netloc, parsed.path or "/", parsed.params, parsed.query, "")
    )


def default_headers(user_agent: str | None = None) -> dict[str, str]:
    """Honest, identifiable headers.

    The user agent names the tool and links to its homepage so site owners can
    identify and contact us. It deliberately does not impersonate a browser
    (design document section 13).
    """
    return {
        "User-Agent": user_agent or settings.user_agent,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip, deflate",
        "Connection": "close",
    }


class Fetcher:
    """An async HTTP client that only ever talks to validated public hosts."""

    def __init__(
        self,
        *,
        timeout: float | None = None,
        max_bytes: int | None = None,
        max_redirects: int | None = None,
        user_agent: str | None = None,
    ) -> None:
        self.timeout = timeout or settings.request_timeout_seconds
        self.max_bytes = max_bytes or settings.max_response_bytes
        self.max_redirects = max_redirects or settings.max_redirects
        self.headers = default_headers(user_agent)
        self._client: httpx.AsyncClient | None = None

    async def __aenter__(self) -> Fetcher:
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(self.timeout),
            follow_redirects=False,  # every hop is validated by hand
            headers=self.headers,
            limits=httpx.Limits(max_connections=8, max_keepalive_connections=0),
            verify=True,
        )
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def fetch(self, url: str) -> FetchResult:
        """Fetch a URL, validating the target and every redirect hop."""
        if self._client is None:  # pragma: no cover - guarded by context manager
            raise RuntimeError("Fetcher must be used as an async context manager.")

        started = time.monotonic()
        current = url
        chain: list[str] = []

        for hop in range(self.max_redirects + 1):
            safe = validate_target_url(current)
            response = await self._request(safe, current)

            if response.status_code in REDIRECT_STATUSES:
                location = response.headers.get("location")
                await response.aclose()
                if not location:
                    raise FetchError(
                        "The site returned a redirect without a destination.",
                        detail=f"{response.status_code} with no Location header at {current}",
                    )
                # Relative redirects resolve against the *current* URL.
                nxt = urljoin(current, location)
                if hop == self.max_redirects:
                    raise FetchError(
                        "The target site redirected too many times.",
                        detail=f"exceeded {self.max_redirects} redirects ending at {nxt}",
                    )
                chain.append(current)
                logger.info("redirect %s -> %s", current, nxt)
                current = nxt
                continue

            return await self._read_body(
                response,
                final_url=current,
                chain=chain,
                elapsed=time.monotonic() - started,
            )

        raise FetchError("The target site redirected too many times.")

    async def _request(self, safe: SafeURL, original_url: str) -> httpx.Response:
        assert self._client is not None

        if settings.allow_private_networks:
            # Dev/test mode: no IP pinning, connect by name to local fixtures.
            request_url, extensions = original_url, {}
            headers: dict[str, str] = {}
        else:
            request_url = _pinned_url(safe, original_url)
            # Host header and SNI keep TLS verification bound to the real name,
            # while the socket goes to the IP we already checked.
            headers = {"Host": safe.netloc}
            extensions = {"sni_hostname": safe.hostname}

        request = self._client.build_request(
            "GET", request_url, headers=headers, extensions=extensions
        )
        try:
            return await self._client.send(request, stream=True)
        except httpx.TimeoutException as exc:
            raise FetchTimeoutError(detail=f"timeout fetching {original_url}: {exc}") from exc
        except httpx.TooManyRedirects as exc:  # pragma: no cover - we disable redirects
            raise FetchError(detail=str(exc)) from exc
        except httpx.HTTPError as exc:
            raise FetchError(
                "The target page could not be retrieved.",
                detail=f"{type(exc).__name__} fetching {original_url}: {exc}",
            ) from exc

    async def _read_body(
        self,
        response: httpx.Response,
        *,
        final_url: str,
        chain: list[str],
        elapsed: float,
    ) -> FetchResult:
        content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()

        try:
            if response.status_code >= 400:
                raise FetchError(
                    f"The target site returned HTTP {response.status_code}.",
                    detail=f"HTTP {response.status_code} for {final_url}",
                    http_status=response.status_code,
                )

            if content_type and not content_type.startswith(PARSEABLE_CONTENT_TYPES):
                raise FetchError(
                    f"The target returned {content_type}, which is not an HTML page.",
                    detail=f"unsupported content-type {content_type} at {final_url}",
                )

            # Trust Content-Length when present, but still enforce while streaming
            # because it can be absent, wrong, or chunked.
            declared = response.headers.get("content-length")
            if declared and declared.isdigit() and int(declared) > self.max_bytes:
                raise ResponseTooLargeError(
                    detail=f"content-length {declared} exceeds {self.max_bytes} at {final_url}"
                )

            chunks: list[bytes] = []
            total = 0
            async for chunk in response.aiter_bytes():
                total += len(chunk)
                if total > self.max_bytes:
                    raise ResponseTooLargeError(
                        detail=f"body exceeded {self.max_bytes} bytes at {final_url}"
                    )
                chunks.append(chunk)

            body = b"".join(chunks)
        except httpx.TimeoutException as exc:
            raise FetchTimeoutError(detail=f"timeout reading {final_url}: {exc}") from exc
        finally:
            await response.aclose()

        encoding = response.charset_encoding or "utf-8"
        try:
            html = body.decode(encoding, errors="replace")
        except LookupError:  # server advertised an encoding Python does not know
            html = body.decode("utf-8", errors="replace")

        return FetchResult(
            url=final_url,
            status_code=response.status_code,
            html=html,
            content_type=content_type or "text/html",
            elapsed_seconds=elapsed,
            redirect_chain=chain,
        )


async def fetch_once(url: str, **kwargs: object) -> FetchResult:
    """Convenience wrapper for a single one-off fetch."""
    async with Fetcher(**kwargs) as fetcher:  # type: ignore[arg-type]
        return await fetcher.fetch(url)


__all__ = [
    "BlockedURLError",
    "FetchResult",
    "Fetcher",
    "default_headers",
    "fetch_once",
]
