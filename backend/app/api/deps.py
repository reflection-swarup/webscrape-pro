"""Shared FastAPI dependencies."""

from __future__ import annotations

from collections.abc import Generator

from fastapi import Query, Request
from slowapi import Limiter
from slowapi.util import get_remote_address
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import get_db

# Rate limiting keyed by client address (design document section 12). Behind a
# proxy this needs the proxy to set X-Forwarded-For and uvicorn to run with
# --proxy-headers, which the compose file does.
limiter = Limiter(
    key_func=get_remote_address,
    storage_uri=settings.redis_url,
    strategy="fixed-window",
)

SCRAPE_RATE_LIMIT = f"{settings.rate_limit_scrape_per_minute}/minute"

# Browser rendering and page analysis are far more expensive than a DB read, so
# the interactive tools get their own tighter budget.
TOOLS_RATE_LIMIT = f"{max(settings.rate_limit_scrape_per_minute * 2, 10)}/minute"


def db_session() -> Generator[Session, None, None]:
    yield from get_db()


class Pagination:
    """Standard ``limit``/``offset`` query parameters."""

    def __init__(
        self,
        limit: int = Query(default=50, ge=1, le=500, description="Rows per page"),
        offset: int = Query(default=0, ge=0, description="Rows to skip"),
    ) -> None:
        self.limit = limit
        self.offset = offset


def client_id(request: Request) -> str:
    """Best-effort caller identity.

    Authentication is phase 4 in the roadmap. Until then jobs are anonymous and
    this only exists so the column is populated and the API surface does not
    have to change when real users arrive.
    """
    return get_remote_address(request)
