"""``POST /scrape`` -- create a scraping job (design document section 9)."""

# NOTE: no `from __future__ import annotations` here. The @limiter.limit
# decorator wraps these handlers, and FastAPI would then resolve their
# stringised annotations against slowapi's module globals instead of this
# one, turning the request body into a query parameter.
from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.orm import Session

from app.api.deps import SCRAPE_RATE_LIMIT, client_id, db_session, limiter
from app.core.config import settings
from app.core.errors import JobLimitExceededError
from app.core.logging import get_logger
from app.core.security import validate_target_url
from app.schemas.common import ErrorResponse
from app.schemas.scrape import ScrapeJobCreatedResponse, ScrapeRequest
from app.services import job_service
from app.workers.tasks import run_scrape_job

logger = get_logger(__name__)

router = APIRouter(tags=["scraping"])


@router.post(
    "/scrape",
    response_model=ScrapeJobCreatedResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Create a scraping job",
    responses={
        400: {"model": ErrorResponse, "description": "Invalid or blocked URL"},
        429: {"model": ErrorResponse, "description": "Rate limit exceeded"},
    },
)
@limiter.limit(SCRAPE_RATE_LIMIT)
def create_scrape_job(
    request: Request,
    payload: ScrapeRequest,
    db: Session = Depends(db_session),
) -> ScrapeJobCreatedResponse:
    """Queue a scraping job and return its ID immediately.

    The request never waits for the crawl: a long scrape would hold the
    connection open for minutes and time out behind any reverse proxy
    (design document section 8).
    """
    # Validate the URL *before* creating a row, so a blocked target is a clean
    # 400 rather than a job that exists only to fail.
    validate_target_url(payload.target_url)

    if payload.max_pages > settings.max_pages_per_job:
        raise JobLimitExceededError(
            f"max_pages cannot exceed {settings.max_pages_per_job}."
        )
    if payload.max_records > settings.max_records_per_job:
        raise JobLimitExceededError(
            f"max_records cannot exceed {settings.max_records_per_job}."
        )

    config, config_id = job_service.resolve_config(
        db, config=payload.config, config_id=payload.config_id
    )

    job = job_service.create_job(
        db,
        target_url=payload.target_url,
        config=config,
        config_id=config_id,
        max_pages=payload.max_pages,
        run_options={
            "max_records": payload.max_records,
            "respect_robots": payload.respect_robots,
            "delay_seconds": payload.delay_seconds,
            "output_format": payload.output_format.value,
        },
        user_id=client_id(request),
    )

    run_scrape_job.delay(str(job.id))
    logger.info("queued job %s", job.id)

    prefix = settings.api_v1_prefix
    return ScrapeJobCreatedResponse(
        job_id=job.id,
        status=job.status.value,
        target_url=job.target_url,
        status_url=f"{prefix}/scrape/{job.id}",
        results_url=f"{prefix}/scrape/{job.id}/results",
    )
