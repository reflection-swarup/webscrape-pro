"""Job status, results, history and cancellation."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from app.api.deps import Pagination, client_id, db_session
from app.core.config import settings
from app.models.job import JobStatus
from app.schemas.common import ErrorResponse, LimitsResponse
from app.schemas.job import (
    JobDetail,
    JobListResponse,
    JobLogEntry,
    JobResultsResponse,
    JobSummary,
    RecordOut,
)
from app.services import job_service

router = APIRouter(tags=["jobs"])

NOT_FOUND = {404: {"model": ErrorResponse, "description": "Job not found"}}


def _columns_for(job) -> list[str]:
    """Column order taken from the job's own configuration."""
    fields = (job.configuration or {}).get("fields", [])
    return [field["name"] for field in fields if isinstance(field, dict) and "name" in field]


@router.get(
    "/limits",
    response_model=LimitsResponse,
    tags=["system"],
    summary="Resource limits enforced by this server",
)
def get_limits() -> LimitsResponse:
    """Report the caps a job is subject to, so clients can validate up front."""
    return LimitsResponse(
        max_pages_per_job=settings.max_pages_per_job,
        max_records_per_job=settings.max_records_per_job,
        max_job_duration_seconds=settings.max_job_duration_seconds,
        max_response_bytes=settings.max_response_bytes,
        default_delay_seconds=settings.default_delay_seconds,
        respect_robots_txt=settings.respect_robots_txt,
        user_agent=settings.user_agent,
    )


@router.get(
    "/scrape/{job_id}",
    response_model=JobDetail,
    summary="Get job status and progress",
    responses=NOT_FOUND,
)
def get_job_status(
    request: Request, job_id: uuid.UUID, db: Session = Depends(db_session)
) -> JobDetail:
    """Status, live counters, timeline and the quality/health reports."""
    job = job_service.get_job(db, job_id, owner=client_id(request))

    detail = JobDetail.model_validate(job)
    detail.progress_percent = job.progress_percent
    detail.logs = [JobLogEntry(**entry) for entry in (job.logs or [])]
    return detail


@router.get(
    "/scrape/{job_id}/results",
    response_model=JobResultsResponse,
    summary="Get extracted records",
    responses=NOT_FOUND,
)
def get_job_results(
    request: Request,
    job_id: uuid.UUID,
    pagination: Pagination = Depends(),
    valid_only: bool = Query(
        default=False,
        description="Return only records that passed validation",
    ),
    db: Session = Depends(db_session),
) -> JobResultsResponse:
    """Paged records for a job. Safe to call while the job is still running."""
    job = job_service.get_job(db, job_id, owner=client_id(request))
    records, total = job_service.get_records(
        db,
        job_id,
        limit=pagination.limit,
        offset=pagination.offset,
        valid_only=valid_only,
    )

    return JobResultsResponse(
        job_id=job.id,
        status=job.status,
        columns=_columns_for(job),
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
        records=[RecordOut.model_validate(record) for record in records],
    )


@router.get(
    "/jobs",
    response_model=JobListResponse,
    summary="List job history",
)
def list_job_history(
    request: Request,
    pagination: Pagination = Depends(),
    job_status: JobStatus | None = Query(default=None, alias="status"),
    db: Session = Depends(db_session),
) -> JobListResponse:
    """Newest-first job history (design document section 4.11)."""
    jobs, total = job_service.list_jobs(
        db,
        limit=pagination.limit,
        offset=pagination.offset,
        status=job_status,
        owner=client_id(request),
    )
    return JobListResponse(
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
        jobs=[JobSummary.model_validate(job) for job in jobs],
    )


@router.post(
    "/scrape/{job_id}/cancel",
    response_model=JobSummary,
    summary="Cancel a queued or running job",
    responses=NOT_FOUND,
)
def cancel_job(
    request: Request, job_id: uuid.UUID, db: Session = Depends(db_session)
) -> JobSummary:
    """Request cancellation.

    A queued job never starts. A running worker notices at its next page
    boundary, so cancellation is prompt but not instantaneous.
    """
    job = job_service.request_cancel(db, job_id, owner=client_id(request))
    return JobSummary.model_validate(job)


@router.delete(
    "/scrape/{job_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    summary="Delete a job and its records",
    responses=NOT_FOUND,
)
def delete_job(
    request: Request, job_id: uuid.UUID, db: Session = Depends(db_session)
) -> None:
    """Delete a job. Its records go with it via ON DELETE CASCADE."""
    job = job_service.get_job(db, job_id, owner=client_id(request))
    db.delete(job)
    db.commit()
