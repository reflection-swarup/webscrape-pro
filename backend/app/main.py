"""FastAPI application entry point.

Error handling policy (design document section 11): every failure leaves this
application as ``{"code": ..., "message": ...}``. Tracebacks, SQL, internal
hostnames and library errors are logged server-side and never serialised into a
response.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from sqlalchemy import text

from app import __version__
from app.api.deps import limiter
from app.api.routes import configs, exports, jobs, scrape, tools
from app.core.config import settings
from app.core.errors import WebScrapeError
from app.core.logging import get_logger, setup_logging
from app.db.session import engine
from app.schemas.common import ErrorResponse, HealthResponse

setup_logging()
logger = get_logger(__name__)

DESCRIPTION = """
Extract structured data from publicly accessible websites.

Submit a target URL and an extraction configuration; the job runs in the
background and the results can be downloaded as CSV, Excel or JSON.

**Before you scrape:** only use this against sites where automated access is
permitted. The service checks `robots.txt`, refuses private network targets,
and enforces per-job page, record, size and duration limits.
"""


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    logger.info(
        "starting %s v%s (%s)", settings.app_name, __version__, settings.environment
    )
    if not settings.is_production:
        # Development convenience. Production uses Alembic migrations, run as a
        # separate step so schema changes are reviewed rather than implicit.
        from app.db.session import init_db

        try:
            init_db()
            logger.info("database tables ensured")
        except Exception as exc:
            logger.warning("could not initialise database: %s", exc)

    yield
    logger.info("shutting down")


def create_app() -> FastAPI:
    app = FastAPI(
        title=settings.app_name,
        description=DESCRIPTION,
        version=__version__,
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
    )

    app.state.limiter = limiter
    app.add_middleware(SlowAPIMiddleware)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["*"],
        # The frontend reads the download filename off this header.
        expose_headers=["Content-Disposition"],
    )

    _register_error_handlers(app)

    prefix = settings.api_v1_prefix
    app.include_router(scrape.router, prefix=prefix)
    app.include_router(jobs.router, prefix=prefix)
    app.include_router(exports.router, prefix=prefix)
    app.include_router(configs.router, prefix=prefix)
    app.include_router(tools.router, prefix=prefix)

    @app.get("/health", response_model=HealthResponse, tags=["system"])
    def health() -> HealthResponse:
        """Liveness and dependency check used by Docker and load balancers."""
        database = "ok"
        try:
            with engine.connect() as connection:
                connection.execute(text("SELECT 1"))
        except Exception as exc:
            logger.warning("health: database unreachable: %s", exc)
            database = "unavailable"

        broker = "ok"
        try:
            from redis import Redis

            client = Redis.from_url(settings.celery_broker_url, socket_connect_timeout=2)
            client.ping()
            client.close()
        except Exception as exc:
            logger.warning("health: broker unreachable: %s", exc)
            broker = "unavailable"

        return HealthResponse(
            status="ok" if database == "ok" and broker == "ok" else "degraded",
            version=__version__,
            environment=settings.environment,
            database=database,
            broker=broker,
        )

    @app.get("/", include_in_schema=False)
    def root() -> dict[str, str]:
        return {
            "name": settings.app_name,
            "version": __version__,
            "docs": "/docs",
            "health": "/health",
        }

    return app


def _register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(WebScrapeError)
    async def handle_app_error(_request: Request, exc: WebScrapeError) -> JSONResponse:
        # exc.detail is the internal explanation; it is logged, never returned.
        if exc.status_code >= 500:
            logger.error("%s: %s | %s", exc.code, exc.message, exc.detail)
        else:
            logger.info("%s: %s | %s", exc.code, exc.message, exc.detail)
        return JSONResponse(status_code=exc.status_code, content=exc.to_dict())

    @app.exception_handler(RateLimitExceeded)
    async def handle_rate_limit(
        _request: Request, exc: RateLimitExceeded
    ) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            content=ErrorResponse(
                code="rate_limited",
                message=(
                    "Too many requests. Scraping is rate limited to protect both "
                    "this service and the sites it fetches."
                ),
            ).model_dump(),
            headers={"Retry-After": "60"},
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        # Pydantic's messages are useful and safe here: they describe the
        # caller's own payload, not our internals.
        problems = [
            {
                "field": ".".join(str(part) for part in error["loc"][1:]) or "body",
                "problem": error["msg"],
            }
            for error in exc.errors()[:10]
        ]
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content={
                "code": "validation_error",
                "message": "The request could not be processed.",
                "problems": problems,
            },
        )

    @app.exception_handler(Exception)
    async def handle_unexpected(_request: Request, exc: Exception) -> JSONResponse:
        logger.exception("unhandled error: %s", exc)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=ErrorResponse(
                code="internal_error",
                message=(
                    "An unexpected error occurred. The details have been logged."
                ),
            ).model_dump(),
        )


app = create_app()
