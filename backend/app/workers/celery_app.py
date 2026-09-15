"""Celery application (design document section 8).

``POST /scrape`` must return immediately with a job ID; the crawl itself can run
for minutes. The API therefore only writes a QUEUED row and publishes a task,
and everything slow happens in this worker.

Time limits are set slightly above the pipeline's own duration cap so the
pipeline gets the chance to fail cleanly, record its error and mark the job
FAILED, rather than being killed mid-write by Celery.
"""

from __future__ import annotations

from celery import Celery

from app.core.config import settings

celery_app = Celery(
    "webscrape",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
    include=["app.workers.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    # Give the pipeline a minute of headroom to finish its own cleanup.
    task_soft_time_limit=settings.max_job_duration_seconds + 30,
    task_time_limit=settings.max_job_duration_seconds + 60,
    # Scraping tasks are long and stateful: never hand a second one to a worker
    # that is still busy, and only acknowledge after the work is done so a
    # crashed worker's job is retried rather than silently lost.
    worker_prefetch_multiplier=1,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    result_expires=60 * 60 * 24,
    broker_connection_retry_on_startup=True,
    task_track_started=True,
)

__all__ = ["celery_app"]
