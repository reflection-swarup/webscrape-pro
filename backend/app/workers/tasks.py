"""Celery tasks: the actual scraping work.

The task is a thin, careful wrapper around :class:`ScrapePipeline`. Its job is to
move a row through QUEUED -> RUNNING -> COMPLETED/FAILED/CANCELLED and make sure
that *whatever* happens, the row ends in a terminal state with a message a user
can act on. A job stuck in RUNNING forever is the worst outcome, so the failure
paths get more care here than the success path.
"""

from __future__ import annotations

import asyncio
import uuid

from celery.exceptions import SoftTimeLimitExceeded

from app.core.errors import WebScrapeError
from app.core.logging import JobLogCollector, get_logger, setup_logging
from app.db.session import SessionLocal
from app.models.job import JobStatus
from app.schemas.extraction import ExtractionConfig
from app.services import job_service
from app.services.pipeline import (
    JobCancelledError,
    PipelineResult,
    ProgressUpdate,
    ScrapePipeline,
)
from app.workers.celery_app import celery_app

setup_logging()
logger = get_logger(__name__)


@celery_app.task(name="webscrape.run_scrape_job", bind=True)
def run_scrape_job(self, job_id: str) -> dict[str, object]:
    """Run one scraping job to completion."""
    job_uuid = uuid.UUID(job_id)
    db = SessionLocal()
    job_logger = JobLogCollector(job_id)

    try:
        job = job_service.get_job(db, job_uuid)

        if job.status is JobStatus.CANCELLED:
            logger.info("job %s was cancelled before it started", job_id)
            return {"job_id": job_id, "status": JobStatus.CANCELLED.value}

        config = ExtractionConfig.model_validate(job.configuration)
        options = job.run_options or {}

        job_service.mark_running(db, job)

        def on_progress(update: ProgressUpdate) -> None:
            job_service.update_progress(
                db,
                job_uuid,
                pages_fetched=update.pages_fetched,
                records_found=update.records_found,
                records_valid=update.records_valid,
                records_failed=update.records_failed,
                records_duplicate=update.records_duplicate,
                logs=job_logger.entries,
            )

        def should_cancel() -> bool:
            # Uses a fresh read so a cancel issued by the API is seen promptly.
            db.expire_all()
            return job_service.is_cancelled(db, job_uuid)

        pipeline = ScrapePipeline(
            target_url=job.target_url,
            config=config,
            max_pages=job.pages_requested,
            max_records=int(options.get("max_records", 100)),
            respect_robots=bool(options.get("respect_robots", True)),
            delay_seconds=options.get("delay_seconds"),
            job_logger=job_logger,
            on_progress=on_progress,
            should_cancel=should_cancel,
        )

        result: PipelineResult = asyncio.run(pipeline.run())

        job_service.store_records(db, job_uuid, result.records)
        job_logger.info("Export ready")
        job_service.complete_job(db, job_uuid, result, logs=job_logger.entries)

        logger.info(
            "job %s completed: %d valid / %d records over %d pages",
            job_id,
            result.records_valid,
            result.records_found,
            result.pages_fetched,
        )
        return {
            "job_id": job_id,
            "status": JobStatus.COMPLETED.value,
            "records_valid": result.records_valid,
            "records_found": result.records_found,
        }

    except JobCancelledError:
        job_service.fail_job(
            db,
            job_uuid,
            message="Cancelled by request.",
            code="cancelled",
            logs=job_logger.entries,
            status=JobStatus.CANCELLED,
        )
        return {"job_id": job_id, "status": JobStatus.CANCELLED.value}

    except SoftTimeLimitExceeded:
        job_logger.error("The job ran out of time and was stopped.")
        job_service.fail_job(
            db,
            job_uuid,
            message="The job exceeded its maximum allowed duration.",
            code="timeout",
            logs=job_logger.entries,
        )
        return {"job_id": job_id, "status": JobStatus.FAILED.value}

    except WebScrapeError as exc:
        # An expected, explainable failure: robots.txt, a blocked URL, a bad
        # selector. The user sees exc.message; the detail goes to the log only.
        job_logger.exception(exc.message, exc)
        logger.warning("job %s failed: %s (%s)", job_id, exc.code, exc.detail)
        job_service.fail_job(
            db,
            job_uuid,
            message=exc.message,
            code=exc.code,
            logs=job_logger.entries,
        )
        return {"job_id": job_id, "status": JobStatus.FAILED.value, "error": exc.code}

    except Exception as exc:
        job_logger.exception(
            "The job failed because of an unexpected internal error.", exc
        )
        logger.exception("job %s crashed", job_id)
        job_service.fail_job(
            db,
            job_uuid,
            message=(
                "The job failed because of an unexpected internal error. "
                "The technical details have been logged."
            ),
            code="internal_error",
            logs=job_logger.entries,
        )
        return {"job_id": job_id, "status": JobStatus.FAILED.value}

    finally:
        db.close()
