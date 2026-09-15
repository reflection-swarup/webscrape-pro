"""The ``scraped_records`` table: one row per extracted item."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy import Boolean, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, JSONType, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.job import ScrapingJob


class ScrapedRecord(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "scraped_records"

    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("scraping_jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )

    # The cleaned record, keyed by the field names from the extraction config.
    data: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)

    # ---- Provenance ----
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    page_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # ---- Validation outcome ----
    # Invalid records are kept rather than dropped so the user can see *what*
    # failed and fix their selectors, instead of just seeing a smaller count.
    is_valid: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    validation_errors: Mapped[list[str] | None] = mapped_column(JSONType, nullable=True)

    # Stable hash of the deduplication key, used to detect repeats across pages.
    dedupe_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)

    job: Mapped[ScrapingJob] = relationship(back_populates="records")

    __table_args__ = (
        # Results are paged newest-job-first and filtered to valid rows only.
        Index("ix_scraped_records_job_valid", "job_id", "is_valid"),
        Index("ix_scraped_records_job_dedupe", "job_id", "dedupe_hash"),
    )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<ScrapedRecord {self.id} job={self.job_id} valid={self.is_valid}>"
