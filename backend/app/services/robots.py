"""robots.txt compliance (design document section 13).

Behaviour follows RFC 9309:

*   ``2xx`` -- parse and obey the published rules.
*   ``4xx`` (including the common 404) -- no rules published, crawling allowed.
*   ``5xx`` or a network failure -- the site's wishes are *unknown*, so the URL
    is treated as disallowed rather than assuming consent.

Results are cached per origin so a 50-page crawl does not re-fetch robots.txt
50 times.
"""

from __future__ import annotations

import enum
import time
from dataclasses import dataclass
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

from app.core.config import settings
from app.core.errors import FetchError, WebScrapeError
from app.core.logging import get_logger
from app.services.fetcher import Fetcher

logger = get_logger(__name__)

# The token a site owner would write in a robots.txt rule to address this tool.
AGENT_TOKEN = "WebScrapePro"

CACHE_TTL_SECONDS = 600


class RobotsStatus(str, enum.Enum):
    RULES = "rules"  # robots.txt fetched and parsed
    ABSENT = "absent"  # 4xx: nothing published, crawling permitted
    UNAVAILABLE = "unavailable"  # 5xx/network error: wishes unknown, refuse


@dataclass(frozen=True)
class RobotsVerdict:
    """The outcome of a robots.txt check for one URL."""

    allowed: bool
    robots_url: str
    has_robots_txt: bool
    crawl_delay: float | None = None
    note: str = ""

    def as_report(self, target_url: str) -> dict[str, object]:
        return {
            "target_url": target_url,
            "robots_url": self.robots_url,
            "allowed": self.allowed,
            "has_robots_txt": self.has_robots_txt,
            "crawl_delay": self.crawl_delay,
            "user_agent": AGENT_TOKEN,
            "note": self.note,
        }


@dataclass(frozen=True)
class _RobotsEntry:
    status: RobotsStatus
    parser: RobotFileParser | None
    note: str


class RobotsCache:
    """Per-origin robots.txt cache with a short TTL."""

    def __init__(self, ttl: int = CACHE_TTL_SECONDS) -> None:
        self._ttl = ttl
        self._entries: dict[str, tuple[float, _RobotsEntry]] = {}

    @staticmethod
    def _origin(url: str) -> str:
        parsed = urlparse(url)
        return f"{parsed.scheme}://{parsed.netloc}"

    async def check(self, url: str, *, fetcher: Fetcher | None = None) -> RobotsVerdict:
        """Return whether ``url`` may be fetched by this crawler."""
        origin = self._origin(url)
        robots_url = urljoin(origin + "/", "robots.txt")

        cached = self._entries.get(origin)
        if cached is not None and (time.monotonic() - cached[0]) < self._ttl:
            entry = cached[1]
        else:
            entry = await self._load(robots_url, fetcher=fetcher)
            self._entries[origin] = (time.monotonic(), entry)

        return self._verdict(url, robots_url, entry)

    async def _load(self, robots_url: str, *, fetcher: Fetcher | None) -> _RobotsEntry:
        owns_fetcher = fetcher is None
        client = fetcher or Fetcher()
        try:
            if owns_fetcher:
                await client.__aenter__()
            result = await client.fetch(robots_url)
        except FetchError as exc:
            if exc.http_status is not None and 400 <= exc.http_status < 500:
                return _RobotsEntry(
                    RobotsStatus.ABSENT,
                    None,
                    "No robots.txt published; crawling is permitted by default.",
                )
            logger.warning("robots.txt unavailable at %s: %s", robots_url, exc.detail)
            return _RobotsEntry(
                RobotsStatus.UNAVAILABLE, None, "robots.txt could not be retrieved."
            )
        except WebScrapeError as exc:
            logger.warning("robots.txt blocked at %s: %s", robots_url, exc.message)
            return _RobotsEntry(
                RobotsStatus.UNAVAILABLE, None, "robots.txt could not be retrieved."
            )
        finally:
            if owns_fetcher:
                await client.__aexit__(None, None, None)

        parser = RobotFileParser()
        parser.set_url(robots_url)
        parser.parse(result.html.splitlines())
        return _RobotsEntry(RobotsStatus.RULES, parser, "robots.txt found and applied.")

    def _verdict(self, url: str, robots_url: str, entry: _RobotsEntry) -> RobotsVerdict:
        if entry.status is RobotsStatus.ABSENT:
            return RobotsVerdict(
                allowed=True,
                robots_url=robots_url,
                has_robots_txt=False,
                note=entry.note,
            )

        if entry.status is RobotsStatus.UNAVAILABLE:
            return RobotsVerdict(
                allowed=False,
                robots_url=robots_url,
                has_robots_txt=False,
                note=(
                    "robots.txt could not be retrieved, so crawling is not permitted. "
                    "This is a deliberately conservative default."
                ),
            )

        parser = entry.parser
        assert parser is not None  # RULES always carries a parser
        allowed = parser.can_fetch(AGENT_TOKEN, url)
        delay = parser.crawl_delay(AGENT_TOKEN)
        return RobotsVerdict(
            allowed=allowed,
            robots_url=robots_url,
            has_robots_txt=True,
            crawl_delay=float(delay) if delay is not None else None,
            note=(
                entry.note
                if allowed
                else "This path is disallowed by the site's robots.txt."
            ),
        )

    def clear(self) -> None:
        self._entries.clear()


# Shared across a worker process; the TTL keeps it from going stale.
robots_cache = RobotsCache()


async def check_url(url: str, *, fetcher: Fetcher | None = None) -> RobotsVerdict:
    """Check one URL against its site's robots.txt."""
    if not settings.respect_robots_txt:
        return RobotsVerdict(
            allowed=True,
            robots_url=urljoin(url, "/robots.txt"),
            has_robots_txt=False,
            note="robots.txt checking is disabled in this environment.",
        )
    return await robots_cache.check(url, fetcher=fetcher)
