"""Shared FastAPI dependencies."""

from __future__ import annotations

from collections.abc import Generator

from fastapi import Query, Request
from slowapi import Limiter
from slowapi.util import get_remote_address
from sqlalchemy.orm import Session

from app.core.auth import ANONYMOUS, API_KEY_HEADER, Principal, authenticate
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


def require_api_key(request: Request) -> Principal:
    """Authenticate the caller and stash the result on the request.

    Applied once to the whole v1 router in ``main.py`` rather than per route, so
    a newly added endpoint is protected by default. Forgetting to opt in is a
    much likelier mistake than deliberately opting out.
    """
    principal = authenticate(request.headers.get(API_KEY_HEADER))
    request.state.principal = principal
    return principal


def client_id(request: Request) -> str:
    """The authenticated caller's identity, used as the row owner.

    Falls back to the client address only when authentication is disabled, so
    local development keeps the per-caller separation it had before.
    """
    principal: Principal | None = getattr(request.state, "principal", None)
    if principal is not None and principal is not ANONYMOUS:
        return principal.id
    if settings.auth_enabled:
        # Reached only if a route asks for the owner without depending on
        # require_api_key. Authenticate here rather than silently widening
        # access to every row owned by "anonymous".
        return authenticate(request.headers.get(API_KEY_HEADER)).id
    return get_remote_address(request)
