"""Job status, results and history schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, computed_field

from app.models.job import JobStatus


class JobLogEntry(BaseModel):
    timestamp: str
    level: str
    message: str


class JobCounters(BaseModel):
    pages_fetched: int = 0
    pages_requested: int = 0
    records_found: int = 0
    records_valid: int = 0
    records_failed: int = 0
    records_duplicate: int = 0


class JobSummary(BaseModel):
    """Row shape for the job-history page."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    target_url: str
    status: JobStatus
    created_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None

    records_found: int = 0
    records_valid: int = 0
    records_failed: int = 0
    records_duplicate: int = 0

    error_message: str | None = None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def duration_seconds(self) -> float | None:
        if self.started_at is None or self.completed_at is None:
            return None
        return round((self.completed_at - self.started_at).total_seconds(), 2)


class JobDetail(JobSummary):
    """Full job view used by the live status panel."""

    pages_fetched: int = 0
    pages_requested: int = 0
    progress_percent: int = 0
    error_code: str | None = None
    configuration: dict[str, Any] = Field(default_factory=dict)

    logs: list[JobLogEntry] = Field(default_factory=list)
    quality_report: dict[str, Any] | None = None
    selector_health: dict[str, Any] | None = None
    robots_report: dict[str, Any] | None = None


class RecordOut(BaseModel):
    """One extracted item."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    data: dict[str, Any]
    source_url: str | None = None
    page_number: int = 1
    position: int = 0
    is_valid: bool = True
    validation_errors: list[str] | None = None


class JobResultsResponse(BaseModel):
    job_id: uuid.UUID
    status: JobStatus
    columns: list[str] = Field(description="Field order from the extraction config")
    total: int
    limit: int
    offset: int
    records: list[RecordOut]


class JobListResponse(BaseModel):
    total: int
    limit: int
    offset: int
    jobs: list[JobSummary]
