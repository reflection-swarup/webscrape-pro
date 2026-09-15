"""Request/response schemas for creating scraping jobs."""

from __future__ import annotations

import uuid
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.config import settings
from app.schemas.common import ExportFormat
from app.schemas.extraction import ExtractionConfig


class ScrapeRequest(BaseModel):
    """Body of ``POST /api/v1/scrape`` (design document section 4.1)."""

    model_config = ConfigDict(extra="forbid")

    target_url: str = Field(
        description="Public http(s) URL to scrape",
        examples=["https://books.toscrape.com/"],
    )

    # Supply the recipe inline, or reference a saved configuration by id.
    config: ExtractionConfig | None = None
    config_id: uuid.UUID | None = None

    max_pages: int = Field(default=1, ge=1, le=settings.max_pages_per_job)
    max_records: int = Field(default=100, ge=1, le=settings.max_records_per_job)
    output_format: ExportFormat = ExportFormat.CSV

    respect_robots: bool = Field(
        default=True,
        description=(
            "Check robots.txt before fetching. Can only be relaxed when the "
            "server allows it; it is forced on in production."
        ),
    )
    delay_seconds: float | None = Field(
        default=None,
        ge=0,
        le=30,
        description="Politeness delay between page requests",
    )

    @model_validator(mode="after")
    def _exactly_one_config_source(self) -> ScrapeRequest:
        if self.config is None and self.config_id is None:
            raise ValueError("Provide either 'config' or 'config_id'.")
        if self.config is not None and self.config_id is not None:
            raise ValueError("Provide only one of 'config' or 'config_id', not both.")
        return self

    @model_validator(mode="after")
    def _enforce_robots_in_production(self) -> ScrapeRequest:
        # Responsible-scraping posture (design document section 13): the opt-out
        # exists for local demo fixtures only.
        if settings.respect_robots_txt and not self.respect_robots:
            self.respect_robots = True
        return self


class ScrapeJobCreatedResponse(BaseModel):
    """Returned immediately by ``POST /scrape``; the work happens in a worker."""

    job_id: uuid.UUID
    status: str
    target_url: str
    message: str = "Scraping job queued."
    status_url: str
    results_url: str


class PreviewRequest(BaseModel):
    """Body of ``POST /tools/preview`` -- the dry-run feature.

    Fetches a single page and extracts a handful of records synchronously so the
    user can confirm their selectors before committing to a full job.
    """

    model_config = ConfigDict(extra="forbid")

    target_url: str
    config: ExtractionConfig
    limit: int = Field(default=5, ge=1, le=25)


class PreviewResponse(BaseModel):
    target_url: str
    rendered_with: str = Field(description="'static' or 'dynamic'")
    item_selector: str | None = Field(
        description="The selector used, inferred when not supplied"
    )
    items_found: int
    records: list[dict[str, Any]]
    field_hit_rate: dict[str, float] = Field(
        description="Fraction of sampled items where each field matched (0.0-1.0)"
    )
    warnings: list[str] = Field(default_factory=list)
    robots_allowed: bool | None = None


class AutoDetectRequest(BaseModel):
    """Body of ``POST /tools/autodetect`` -- propose a config from a URL alone."""

    model_config = ConfigDict(extra="forbid")

    target_url: str
    render: bool = Field(
        default=False, description="Render with Playwright before analysing"
    )
    max_fields: int = Field(default=8, ge=1, le=20)


class AutoDetectResponse(BaseModel):
    target_url: str
    confidence: float = Field(ge=0.0, le=1.0)
    items_found: int
    suggested_config: ExtractionConfig | None
    sample_records: list[dict[str, Any]] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class RobotsCheckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_url: str


class RobotsCheckResponse(BaseModel):
    target_url: str
    robots_url: str
    allowed: bool
    has_robots_txt: bool
    crawl_delay: float | None = None
    matched_rule: str | None = None
    user_agent: str
    note: str
