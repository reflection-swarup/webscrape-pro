"""The ``scraping_jobs`` table: one row per scrape request."""

from __future__ import annotations

import enum
import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import Enum, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, JSONType, TimestampMixin, TimestampType, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.record import ScrapedRecord


class JobStatus(str, enum.Enum):
    """Lifecycle states from design document section 4.9."""

    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"

    @property
    def is_terminal(self) -> bool:
        return self in {JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED}


class ScrapingJob(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "scraping_jobs"

    # Nullable until authentication lands in phase 4; jobs are anonymous today.
    user_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)

    target_url: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[JobStatus] = mapped_column(
        Enum(JobStatus, native_enum=False, length=16),
        nullable=False,
        default=JobStatus.QUEUED,
        index=True,
    )

    # The resolved extraction configuration this run actually used. Stored
    # inline rather than only as a foreign key so a saved config can be edited
    # later without rewriting the history of jobs that ran against the old one.
    configuration: Mapped[dict[str, Any]] = mapped_column(
        JSONType, nullable=False, default=dict
    )
    config_id: Mapped[uuid.UUID | None] = mapped_column(nullable=True)

    # Per-run settings that are not part of the extraction recipe: record cap,
    # politeness delay, robots opt-out, requested export format. Kept separate
    # so ``configuration`` stays a clean, re-saveable ExtractionConfig.
    run_options: Mapped[dict[str, Any]] = mapped_column(
        JSONType, nullable=False, default=dict
    )

    started_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(TimestampType, nullable=True)

    # ---- Progress / counters ----
    pages_fetched: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    pages_requested: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    records_found: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_valid: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_failed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_duplicate: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # ---- Outcome ----
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # ---- Reports (unique features) ----
    # User-facing timeline, data-quality scorecard, and per-field selector hit
    # rates used for drift detection.
    logs: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONType, nullable=False, default=list
    )
    quality_report: Mapped[dict[str, Any] | None] = mapped_column(JSONType, nullable=True)
    selector_health: Mapped[dict[str, Any] | None] = mapped_column(JSONType, nullable=True)
    robots_report: Mapped[dict[str, Any] | None] = mapped_column(JSONType, nullable=True)

    records: Mapped[list[ScrapedRecord]] = relationship(
        back_populates="job",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    __table_args__ = (
        # The job-history page lists newest-first, optionally filtered by status.
        Index("ix_scraping_jobs_status_created_at", "status", "created_at"),
    )

    @property
    def progress_percent(self) -> int:
        """Coarse progress estimate driven by pages completed."""
        if self.status is JobStatus.COMPLETED:
            return 100
        if self.status in {JobStatus.FAILED, JobStatus.CANCELLED}:
            return 100
        if self.status is JobStatus.QUEUED or self.pages_requested <= 0:
            return 0
        return min(99, int(self.pages_fetched / self.pages_requested * 100))

    @property
    def duration_seconds(self) -> float | None:
        if self.started_at is None or self.completed_at is None:
            return None
        return (self.completed_at - self.started_at).total_seconds()

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<ScrapingJob {self.id} {self.status.value} {self.target_url!r}>"
