"""Working out where page 2 lives (design document section 4.5).

Three strategies are supported, covering how nearly every paginated list works:

``url_pattern``
    ``https://site.com/products?p={page}`` -- the page number is substituted.
``query_param``
    The start URL is reused with ``?page=N`` added or replaced.
``next_selector``
    The next-page link is read out of the rendered page, which is the only
    option when page URLs are opaque tokens.

Every candidate is checked against the start URL's site and against the set of
URLs already visited, so a "next" link pointing back to page 1 ends the crawl
instead of looping forever.
"""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field as dataclass_field
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

from bs4 import BeautifulSoup

from app.core.logging import get_logger
from app.core.security import is_same_site
from app.schemas.extraction import PaginationConfig, PaginationMode

logger = get_logger(__name__)


def _with_query_param(url: str, param: str, value: int) -> str:
    parsed = urlparse(url)
    query = [(key, val) for key, val in parse_qsl(parsed.query) if key != param]
    query.append((param, str(value)))
    return urlunparse(parsed._replace(query=urlencode(query)))


def _strip_fragment(url: str) -> str:
    return urlunparse(urlparse(url)._replace(fragment=""))


@dataclass
class Paginator:
    """Yields successive page URLs for one job."""

    start_url: str
    config: PaginationConfig
    max_pages: int
    visited: set[str] = dataclass_field(default_factory=set)

    def __post_init__(self) -> None:
        self.visited.add(_strip_fragment(self.start_url))

    @property
    def enabled(self) -> bool:
        return self.config.mode is not PaginationMode.NONE and self.max_pages > 1

    def next_url(
        self, *, page_index: int, soup: BeautifulSoup | None, current_url: str
    ) -> str | None:
        """Return the URL of the page after ``page_index`` (1-based), if any.

        ``soup`` is the parsed current page, required only by ``next_selector``.
        """
        if not self.enabled or page_index >= self.max_pages:
            return None

        candidate = self._candidate(page_index=page_index, soup=soup, current_url=current_url)
        if candidate is None:
            return None

        candidate = _strip_fragment(candidate)

        if not is_same_site(self.start_url, candidate):
            logger.info("pagination stopped: %s leaves the start site", candidate)
            return None

        if candidate in self.visited:
            logger.info("pagination stopped: %s was already visited", candidate)
            return None

        self.visited.add(candidate)
        return candidate

    def _candidate(
        self, *, page_index: int, soup: BeautifulSoup | None, current_url: str
    ) -> str | None:
        mode = self.config.mode

        if mode is PaginationMode.URL_PATTERN:
            assert self.config.url_pattern is not None  # enforced by the schema
            number = self.config.start_page + page_index * self.config.step
            return self.config.url_pattern.replace("{page}", str(number))

        if mode is PaginationMode.QUERY_PARAM:
            number = self.config.start_page + page_index * self.config.step
            return _with_query_param(self.start_url, self.config.query_param, number)

        if mode is PaginationMode.NEXT_SELECTOR:
            if soup is None:
                return None
            assert self.config.next_selector is not None  # enforced by the schema
            return self._next_from_page(soup, current_url)

        return None

    def _next_from_page(self, soup: BeautifulSoup, current_url: str) -> str | None:
        selector = self.config.next_selector or ""
        try:
            element = soup.select_one(selector)
        except Exception as exc:  # pragma: no cover - selector is pre-validated
            logger.warning("next_selector %r failed: %s", selector, exc)
            return None

        if element is None:
            return None

        # The selector may point at the <a> itself or at a wrapper around it.
        href = element.get("href")
        if not href:
            anchor = element.select_one("a[href]")
            href = anchor.get("href") if anchor is not None else None

        if not href:
            return None

        href = href[0] if isinstance(href, list) else href
        text = str(href).strip()
        if not text or text.startswith(("#", "javascript:", "mailto:")):
            return None

        return urljoin(current_url, text)
