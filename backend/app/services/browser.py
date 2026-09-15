"""JavaScript rendering with Playwright (design document section 4.4).

A headless browser is a much larger attack surface than an HTTP client: the page
itself decides what to request next. Two controls keep it inside the same
boundary as the static fetcher:

*   The target URL is validated before navigation, exactly as in ``fetcher.py``.
*   Every sub-request the page makes is intercepted and re-validated, so a page
    cannot use ``fetch('http://169.254.169.254/')`` to reach the metadata
    service from inside the browser.

Images, fonts and media are also blocked. They are never part of the extracted
text, and skipping them typically halves render time.

The browser is launched once per job, not once per page. Chromium startup costs
roughly a second, which would otherwise dominate a 50-page crawl.
"""

from __future__ import annotations

import contextlib
import time
from types import TracebackType

from app.core.config import settings
from app.core.errors import RenderError, WebScrapeError
from app.core.logging import get_logger
from app.core.security import validate_target_url
from app.services.fetcher import FetchResult, default_headers

logger = get_logger(__name__)

# Resource types that never contribute to extracted data.
BLOCKED_RESOURCE_TYPES = frozenset({"image", "media", "font", "stylesheet"})

DEFAULT_WAIT_UNTIL = "domcontentloaded"

# Extra settling time for client-rendered content after the DOM is ready.
NETWORK_IDLE_TIMEOUT_MS = 5_000


class BrowserRenderer:
    """A pooled headless Chromium used to render JavaScript-heavy pages."""

    def __init__(
        self,
        *,
        timeout: float | None = None,
        user_agent: str | None = None,
        block_resources: bool = True,
    ) -> None:
        self.timeout_ms = int((timeout or settings.request_timeout_seconds) * 1000)
        self.user_agent = user_agent or settings.user_agent
        self.block_resources = block_resources
        self._playwright = None
        self._browser = None
        self._context = None

    async def __aenter__(self) -> BrowserRenderer:
        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:  # pragma: no cover - dependency is pinned
            raise RenderError(
                "JavaScript rendering is not available on this server.",
                detail=f"playwright import failed: {exc}",
            ) from exc

        try:
            self._playwright = await async_playwright().start()
            self._browser = await self._playwright.chromium.launch(
                headless=True,
                args=[
                    "--disable-dev-shm-usage",  # avoids crashes in small containers
                    "--disable-gpu",
                    "--no-sandbox",
                ],
            )
            self._context = await self._browser.new_context(
                user_agent=self.user_agent,
                extra_http_headers={
                    key: value
                    for key, value in default_headers(self.user_agent).items()
                    # Playwright manages these itself and rejects overrides.
                    if key.lower() not in {"user-agent", "accept-encoding", "connection"}
                },
                java_script_enabled=True,
                ignore_https_errors=False,
                viewport={"width": 1366, "height": 900},
            )
            self._context.set_default_timeout(self.timeout_ms)
        except Exception as exc:
            await self.__aexit__(None, None, None)
            raise RenderError(
                "The rendering browser could not be started.",
                detail=f"playwright launch failed: {exc}",
            ) from exc

        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        for resource, closer in (
            (self._context, "close"),
            (self._browser, "close"),
            (self._playwright, "stop"),
        ):
            if resource is None:
                continue
            try:
                await getattr(resource, closer)()
            except Exception as cleanup_error:  # pragma: no cover - best effort
                logger.warning("browser cleanup failed: %s", cleanup_error)
        self._context = self._browser = self._playwright = None

    async def render(
        self,
        url: str,
        *,
        wait_for_selector: str | None = None,
        wait_ms: int = 0,
    ) -> FetchResult:
        """Navigate to ``url`` and return the rendered HTML."""
        if self._context is None:  # pragma: no cover - guarded by context manager
            raise RuntimeError("BrowserRenderer must be used as an async context manager.")

        validate_target_url(url)  # raises before a single byte is requested

        started = time.monotonic()
        page = await self._context.new_page()

        try:
            await page.route("**/*", self._guard_request)

            response = await page.goto(url, wait_until=DEFAULT_WAIT_UNTIL)
            status = response.status if response is not None else 0

            if response is not None and status >= 400:
                raise RenderError(
                    f"The target site returned HTTP {status}.",
                    detail=f"HTTP {status} rendering {url}",
                    http_status=status,
                )

            if wait_for_selector:
                try:
                    await page.wait_for_selector(wait_for_selector, timeout=self.timeout_ms)
                except Exception as exc:
                    # Not fatal: extract what rendered and let the extractor
                    # report which fields came back empty.
                    logger.warning(
                        "wait_for_selector %r timed out on %s: %s",
                        wait_for_selector,
                        url,
                        exc,
                    )
            else:
                # networkidle never settles on pages that poll, so a timeout
                # here is expected and simply means "read what rendered".
                with contextlib.suppress(Exception):
                    await page.wait_for_load_state(
                        "networkidle", timeout=NETWORK_IDLE_TIMEOUT_MS
                    )

            if wait_ms:
                await page.wait_for_timeout(min(wait_ms, 10_000))

            html = await page.content()
            final_url = page.url

        except WebScrapeError:
            raise
        except Exception as exc:
            raise RenderError(
                "The page could not be rendered in a browser.",
                detail=f"{type(exc).__name__} rendering {url}: {exc}",
            ) from exc
        finally:
            with contextlib.suppress(Exception):  # best effort
                await page.close()

        if len(html.encode("utf-8", "ignore")) > settings.max_response_bytes:
            raise RenderError(
                "The rendered page exceeded the maximum allowed size.",
                detail=f"rendered DOM over {settings.max_response_bytes} bytes at {url}",
            )

        return FetchResult(
            url=final_url,
            status_code=status or 200,
            html=html,
            content_type="text/html",
            elapsed_seconds=time.monotonic() - started,
            rendered=True,
        )

    async def _guard_request(self, route, request) -> None:
        """Re-validate every sub-request the page tries to make."""
        if self.block_resources and request.resource_type in BLOCKED_RESOURCE_TYPES:
            await route.abort()
            return

        try:
            validate_target_url(request.url)
        except WebScrapeError:
            logger.warning("blocked in-page request to %s", request.url)
            await route.abort()
            return

        await route.continue_()


async def render_once(url: str, **kwargs: object) -> FetchResult:
    """Convenience wrapper that launches a browser for a single render."""
    wait_for_selector = kwargs.pop("wait_for_selector", None)
    async with BrowserRenderer(**kwargs) as renderer:  # type: ignore[arg-type]
        return await renderer.render(url, wait_for_selector=wait_for_selector)  # type: ignore[arg-type]
