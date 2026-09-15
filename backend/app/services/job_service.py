"""Database operations for scraping jobs.

Shared by the API (which creates and reads jobs) and the Celery worker (which
runs and updates them), so the two can never disagree about how a job row is
written.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.errors import JobNotFoundError, ResourceNotFoundError
from app.core.logging import get_logger
from app.models.job import JobStatus, ScrapingJob
from app.models.record import ScrapedRecord
from app.models.scraping_config import ScrapingConfig
from app.schemas.extraction import ExtractionConfig
from app.services.pipeline import PipelineRecord, PipelineResult

logger = get_logger(__name__)

# Records are written in batches; a 5,000-row job would otherwise build one
# enormous INSERT and hold the whole result set in the session identity map.
RECORD_BATCH_SIZE = 500


def _utcnow() -> datetime:
    return datetime.now(UTC)


# --------------------------------------------------------------------------- #
# Creation
# --------------------------------------------------------------------------- #


def resolve_config(
    db: Session, *, config: ExtractionConfig | None, config_id: uuid.UUID | None
) -> tuple[ExtractionConfig, uuid.UUID | None]:
    """Return the configuration to run, whether inline or saved."""
    if config is not None:
        return config, None

    if config_id is None:  # pragma: no cover - the request schema enforces this
        raise ResourceNotFoundError("No extraction configuration was supplied.")

    saved = db.get(ScrapingConfig, config_id)
    if saved is None:
        raise ResourceNotFoundError(
            "The requested saved configuration does not exist.",
            detail=f"config_id={config_id}",
        )

    return ExtractionConfig.model_validate(saved.configuration), saved.id


def create_job(
    db: Session,
    *,
    target_url: str,
    config: ExtractionConfig,
    config_id: uuid.UUID | None = None,
    max_pages: int = 1,
    run_options: dict[str, Any] | None = None,
    user_id: str | None = None,
) -> ScrapingJob:
    """Insert a QUEUED job row."""
    job = ScrapingJob(
        target_url=target_url,
        status=JobStatus.QUEUED,
        configuration=config.model_dump(mode="json"),
        config_id=config_id,
        pages_requested=max_pages,
        run_options=run_options or {},
        user_id=user_id,
        logs=[],
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    logger.info("created job %s for %s", job.id, target_url)
    return job


# --------------------------------------------------------------------------- #
# Reads
# --------------------------------------------------------------------------- #


def get_job(
    db: Session, job_id: uuid.UUID, *, owner: str | None = None
) -> ScrapingJob:
    """Load a job, optionally requiring it to belong to ``owner``.

    A job owned by somebody else raises *not found* rather than *forbidden*.
    Distinguishing the two would confirm that a given job ID exists, which is
    the one fact an unauthorised caller should not be able to learn.
    """
    job = db.get(ScrapingJob, job_id)
    if job is None:
        raise JobNotFoundError(detail=f"job_id={job_id}")
    if owner is not None and job.user_id is not None and job.user_id != owner:
        raise JobNotFoundError(detail=f"job_id={job_id} not owned by {owner}")
    return job


def list_jobs(
    db: Session,
    *,
    limit: int = 20,
    offset: int = 0,
    status: JobStatus | None = None,
    owner: str | None = None,
) -> tuple[list[ScrapingJob], int]:
    query = select(ScrapingJob)
    count_query = select(func.count()).select_from(ScrapingJob)

    if owner is not None:
        # Rows with no owner are unowned and visible to everyone, matching
        # get_job(). That keeps history readable for jobs created before
        # authentication existed instead of silently hiding them.
        mine = or_(ScrapingJob.user_id == owner, ScrapingJob.user_id.is_(None))
        query = query.where(mine)
        count_query = count_query.where(mine)

    if status is not None:
        query = query.where(ScrapingJob.status == status)
        count_query = count_query.where(ScrapingJob.status == status)

    total = db.execute(count_query).scalar_one()
    jobs = (
        db.execute(
            query.order_by(ScrapingJob.created_at.desc()).limit(limit).offset(offset)
        )
        .scalars()
        .all()
    )
    return list(jobs), total


def get_records(
    db: Session,
    job_id: uuid.UUID,
    *,
    limit: int = 100,
    offset: int = 0,
    valid_only: bool = False,
) -> tuple[list[ScrapedRecord], int]:
    query = select(ScrapedRecord).where(ScrapedRecord.job_id == job_id)
    count_query = (
        select(func.count()).select_from(ScrapedRecord).where(ScrapedRecord.job_id == job_id)
    )

    if valid_only:
        query = query.where(ScrapedRecord.is_valid.is_(True))
        count_query = count_query.where(ScrapedRecord.is_valid.is_(True))

    total = db.execute(count_query).scalar_one()
    records = (
        db.execute(
            query.order_by(
                ScrapedRecord.page_number.asc(), ScrapedRecord.position.asc()
            )
            .limit(limit)
            .offset(offset)
        )
        .scalars()
        .all()
    )
    return list(records), total


def all_record_data(
    db: Session, job_id: uuid.UUID, *, valid_only: bool = True
) -> list[dict[str, Any]]:
    """Every record's data for a job, in page order, for export."""
    query = select(ScrapedRecord.data).where(ScrapedRecord.job_id == job_id)
    if valid_only:
        query = query.where(ScrapedRecord.is_valid.is_(True))
    query = query.order_by(ScrapedRecord.page_number.asc(), ScrapedRecord.position.asc())
    return list(db.execute(query).scalars().all())


# --------------------------------------------------------------------------- #
# Status transitions
# --------------------------------------------------------------------------- #


def mark_running(db: Session, job: ScrapingJob) -> None:
    job.status = JobStatus.RUNNING
    job.started_at = _utcnow()
    db.commit()


def update_progress(
    db: Session,
    job_id: uuid.UUID,
    *,
    pages_fetched: int,
    records_found: int,
    records_valid: int,
    records_failed: int,
    records_duplicate: int,
    logs: list[dict[str, str]] | None = None,
) -> None:
    """Write live counters so the frontend can poll for progress."""
    job = db.get(ScrapingJob, job_id)
    if job is None:  # pragma: no cover - the job was deleted mid-run
        return

    job.pages_fetched = pages_fetched
    job.records_found = records_found
    job.records_valid = records_valid
    job.records_failed = records_failed
    job.records_duplicate = records_duplicate
    if logs is not None:
        job.logs = logs
    db.commit()


def store_records(
    db: Session, job_id: uuid.UUID, records: Sequence[PipelineRecord]
) -> None:
    """Persist extracted records in batches."""
    for start in range(0, len(records), RECORD_BATCH_SIZE):
        batch = records[start : start + RECORD_BATCH_SIZE]
        db.add_all(
            [
                ScrapedRecord(
                    job_id=job_id,
                    data=record.data,
                    source_url=record.source_url,
                    page_number=record.page_number,
                    position=record.position,
                    is_valid=record.is_valid,
                    validation_errors=record.validation_errors,
                    dedupe_hash=record.dedupe_hash,
                )
                for record in batch
            ]
        )
        db.commit()


def complete_job(
    db: Session,
    job_id: uuid.UUID,
    result: PipelineResult,
    *,
    logs: list[dict[str, str]],
) -> None:
    job = db.get(ScrapingJob, job_id)
    if job is None:  # pragma: no cover
        return

    job.status = JobStatus.COMPLETED
    job.completed_at = _utcnow()
    job.pages_fetched = result.pages_fetched
    job.records_found = result.records_found
    job.records_valid = result.records_valid
    job.records_failed = result.records_failed
    job.records_duplicate = result.records_duplicate
    job.quality_report = result.quality_report
    job.selector_health = result.selector_health
    job.robots_report = result.robots_report
    job.logs = logs
    job.error_message = None
    job.error_code = None
    db.commit()


def fail_job(
    db: Session,
    job_id: uuid.UUID,
    *,
    message: str,
    code: str,
    logs: list[dict[str, str]] | None = None,
    status: JobStatus = JobStatus.FAILED,
) -> None:
    """Record a terminal failure with a message that is safe to show a user."""
    job = db.get(ScrapingJob, job_id)
    if job is None:  # pragma: no cover
        return

    job.status = status
    job.completed_at = _utcnow()
    job.error_message = message
    job.error_code = code
    if logs is not None:
        job.logs = logs
    db.commit()


def request_cancel(
    db: Session, job_id: uuid.UUID, *, owner: str | None = None
) -> ScrapingJob:
    """Mark a job CANCELLED. A running worker notices at its next page boundary."""
    job = get_job(db, job_id, owner=owner)
    if job.status.is_terminal:
        return job

    job.status = JobStatus.CANCELLED
    job.completed_at = _utcnow()
    job.error_message = "Cancelled by request."
    job.error_code = "cancelled"
    db.commit()
    db.refresh(job)
    return job


def is_cancelled(db: Session, job_id: uuid.UUID) -> bool:
    status = db.execute(
        select(ScrapingJob.status).where(ScrapingJob.id == job_id)
    ).scalar_one_or_none()
    return status is JobStatus.CANCELLED
