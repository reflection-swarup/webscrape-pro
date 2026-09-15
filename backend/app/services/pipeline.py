"""The scraping pipeline.

Implements the flow from design document section 3::

    URL -> fetch -> extract -> normalise -> validate -> deduplicate -> records

The pipeline owns no database session. It reports progress through callbacks and
returns a plain result object, which keeps the whole data path testable without
Postgres, Redis or a Celery worker.

Resource limits are enforced here rather than trusted to the caller: page count,
record count, wall-clock duration and per-request politeness delay.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from typing import Any

from app.core.config import settings
from app.core.errors import (
    ExtractionError,
    JobLimitExceededError,
    RobotsDisallowedError,
    WebScrapeError,
)
from app.core.logging import JobLogCollector
from app.core.security import validate_target_url
from app.schemas.extraction import ExtractionConfig, RenderMode
from app.services import robots
from app.services.browser import BrowserRenderer
from app.services.cleaner import clean_record
from app.services.dedupe import Deduplicator
from app.services.extractor import extract_records, parse_html
from app.services.fetcher import Fetcher, FetchResult
from app.services.paginator import Paginator
from app.services.quality import QualityTracker
from app.services.validator import validate_record


@dataclass
class PipelineRecord:
    """One record ready to be written to the database."""

    data: dict[str, Any]
    source_url: str
    page_number: int
    position: int
    is_valid: bool
    dedupe_hash: str
    validation_errors: list[str] | None = None


@dataclass
class ProgressUpdate:
    pages_fetched: int
    records_found: int
    records_valid: int
    records_failed: int
    records_duplicate: int


@dataclass
class PipelineResult:
    records: list[PipelineRecord]
    pages_fetched: int
    records_found: int
    records_valid: int
    records_failed: int
    records_duplicate: int
    quality_report: dict[str, Any]
    selector_health: dict[str, Any]
    robots_report: dict[str, Any] | None
    item_selector: str | None
    rendered_with: str
    warnings: list[str] = dataclass_field(default_factory=list)


ProgressCallback = Callable[[ProgressUpdate], None]
CancelCheck = Callable[[], bool]


class JobCancelledError(WebScrapeError):
    status_code = 499
    code = "job_cancelled"
    message = "The job was cancelled."


class ScrapePipeline:
    """Runs one scraping job from URL to finished records."""

    def __init__(
        self,
        *,
        target_url: str,
        config: ExtractionConfig,
        max_pages: int = 1,
        max_records: int = 100,
        respect_robots: bool = True,
        delay_seconds: float | None = None,
        job_logger: JobLogCollector,
        on_progress: ProgressCallback | None = None,
        should_cancel: CancelCheck | None = None,
    ) -> None:
        self.target_url = target_url
        self.config = config
        self.max_pages = min(max_pages, settings.max_pages_per_job)
        self.max_records = min(max_records, settings.max_records_per_job)
        self.respect_robots = respect_robots
        self.delay_seconds = (
            delay_seconds
            if delay_seconds is not None
            else (config.delay_seconds or settings.default_delay_seconds)
        )
        self.log = job_logger
        self.on_progress = on_progress
        self.should_cancel = should_cancel

        self.deduper = Deduplicator(config)
        self.tracker = QualityTracker(config=config)
        self._deadline = 0.0
        self._renderer: BrowserRenderer | None = None
        self._rendered_with = "static"
        self._warnings: list[str] = []
        self._item_selector: str | None = config.item_selector
        self._pages_fetched = 0

    # ------------------------------------------------------------------ #
    # Entry point
    # ------------------------------------------------------------------ #

    async def run(self) -> PipelineResult:
        self._deadline = time.monotonic() + settings.max_job_duration_seconds
        records: list[PipelineRecord] = []

        validate_target_url(self.target_url)
        self.log.info("Job started")

        robots_report: dict[str, Any] | None = None

        async with Fetcher() as fetcher:
            if self.respect_robots:
                verdict = await robots.check_url(self.target_url, fetcher=fetcher)
                robots_report = verdict.as_report(self.target_url)
                if not verdict.allowed:
                    self.log.error(f"Blocked by robots.txt: {verdict.note}")
                    raise RobotsDisallowedError(
                        "This URL is disallowed by the site's robots.txt, so the job "
                        "was not run.",
                        detail=f"robots.txt disallows {self.target_url}",
                    )
                if verdict.crawl_delay and verdict.crawl_delay > self.delay_seconds:
                    # The site asked for a slower pace; honour it.
                    self.delay_seconds = min(verdict.crawl_delay, 30.0)
                    self.log.info(
                        f"Honouring robots.txt crawl-delay of {self.delay_seconds:g}s"
                    )
                self.log.info(verdict.note)

            paginator = Paginator(
                start_url=self.target_url,
                config=self.config.pagination,
                max_pages=self.max_pages,
            )

            try:
                await self._crawl(fetcher, paginator, records)
            finally:
                if self._renderer is not None:
                    await self._renderer.__aexit__(None, None, None)
                    self._renderer = None

        self.tracker.pages_fetched = self._pages_fetched
        self.log.info("Validation completed")

        if self.deduper.duplicates:
            self.log.info(f"Duplicate records removed: {self.deduper.duplicates}")

        quality = self.tracker.quality_report()
        health = self.tracker.selector_health()

        for warning in quality["warnings"]:
            self.log.warning(warning)

        self.log.info(
            f"Job completed: {self.tracker.valid_records} valid of "
            f"{self.tracker.total_records} records "
            f"(quality score {quality['score']}/100)"
        )

        return PipelineResult(
            records=records,
            pages_fetched=self._pages_fetched,
            records_found=self.tracker.total_records,
            records_valid=self.tracker.valid_records,
            records_failed=self.tracker.invalid_records,
            records_duplicate=self.deduper.duplicates,
            quality_report=quality,
            selector_health=health,
            robots_report=robots_report,
            item_selector=self._item_selector,
            rendered_with=self._rendered_with,
            warnings=self._warnings,
        )

    # ------------------------------------------------------------------ #
    # Crawl loop
    # ------------------------------------------------------------------ #

    async def _crawl(
        self,
        fetcher: Fetcher,
        paginator: Paginator,
        records: list[PipelineRecord],
    ) -> None:
        current_url: str | None = self.target_url
        page_number = 0

        while current_url and page_number < self.max_pages:
            self._check_limits()
            page_number += 1

            self.log.info(f"Fetching page {page_number}")
            page = await self._fetch_page(fetcher, current_url, first_page=page_number == 1)
            self._pages_fetched = page_number

            try:
                outcome = extract_records(
                    page.html,
                    self.config,
                    base_url=page.url,
                    page_number=page_number,
                    limit=self.max_records - len(records),
                )
            except ExtractionError as exc:
                # One bad page should not kill a multi-page crawl.
                if page_number == 1:
                    raise
                self.log.warning(f"Page {page_number}: {exc.message}")
                break

            self._item_selector = outcome.item_selector
            for warning in outcome.warnings:
                if warning not in self._warnings:
                    self._warnings.append(warning)

            kept = self._process_records(outcome.records, records)
            self.log.info(f"Extracted {kept} records")

            self._emit_progress()

            if len(records) >= self.max_records:
                self.log.info(
                    f"Record limit of {self.max_records} reached; stopping pagination."
                )
                break

            soup = parse_html(page.html) if paginator.enabled else None
            current_url = paginator.next_url(
                page_index=page_number, soup=soup, current_url=page.url
            )

            if current_url and self.delay_seconds:
                await asyncio.sleep(self.delay_seconds)

    async def _fetch_page(
        self, fetcher: Fetcher, url: str, *, first_page: bool
    ) -> FetchResult:
        """Fetch one page, choosing between HTTP and a rendered browser."""
        mode = self.config.render

        if mode is RenderMode.DYNAMIC or self._rendered_with == "dynamic":
            return await self._render(url)

        page = await fetcher.fetch(url)

        if mode is RenderMode.AUTO and first_page and self._looks_empty(page):
            # The static HTML has no items: almost always a client-rendered page.
            # Switch to the browser for the rest of the job.
            self.log.info(
                "No items found in the static HTML; retrying with JavaScript rendering."
            )
            self._rendered_with = "dynamic"
            return await self._render(url)

        return page

    def _looks_empty(self, page: FetchResult) -> bool:
        """True when static extraction cannot find anything on this page."""
        try:
            outcome = extract_records(
                page.html, self.config, base_url=page.url, page_number=1, limit=1
            )
        except ExtractionError:
            return True
        return not outcome.records

    async def _render(self, url: str) -> FetchResult:
        if self._renderer is None:
            self.log.info("Starting the rendering browser")
            self._renderer = await BrowserRenderer().__aenter__()
        self._rendered_with = "dynamic"
        return await self._renderer.render(
            url, wait_for_selector=self.config.wait_for_selector
        )

    # ------------------------------------------------------------------ #
    # Record processing
    # ------------------------------------------------------------------ #

    def _process_records(
        self, raw_records: list[Any], records: list[PipelineRecord]
    ) -> int:
        """Clean, validate and deduplicate one page's worth of records."""
        kept = 0

        for raw in raw_records:
            if len(records) >= self.max_records:
                break

            cleaned = clean_record(raw.values, self.config)
            digest, is_duplicate = self.deduper.check(cleaned.values)

            if is_duplicate:
                self.tracker.observe_duplicate()
                continue

            result = validate_record(
                cleaned.values,
                self.config,
                conversion_errors=cleaned.conversion_errors,
            )
            self.tracker.observe(
                cleaned.values,
                is_valid=result.is_valid,
                conversion_errors=cleaned.conversion_errors,
            )

            records.append(
                PipelineRecord(
                    data=cleaned.values,
                    source_url=raw.source_url,
                    page_number=raw.page_number,
                    position=raw.position,
                    is_valid=result.is_valid,
                    validation_errors=result.errors or None,
                    dedupe_hash=digest,
                )
            )
            kept += 1

        return kept

    # ------------------------------------------------------------------ #
    # Limits and progress
    # ------------------------------------------------------------------ #

    def _check_limits(self) -> None:
        if self.should_cancel is not None and self.should_cancel():
            self.log.warning("Job cancelled by request")
            raise JobCancelledError()

        if time.monotonic() > self._deadline:
            self.log.error("Job exceeded its maximum duration and was stopped.")
            raise JobLimitExceededError(
                f"The job exceeded the maximum duration of "
                f"{settings.max_job_duration_seconds} seconds.",
                detail=f"deadline exceeded for {self.target_url}",
            )

    def _emit_progress(self) -> None:
        if self.on_progress is None:
            return
        self.on_progress(
            ProgressUpdate(
                pages_fetched=self._pages_fetched,
                records_found=self.tracker.total_records,
                records_valid=self.tracker.valid_records,
                records_failed=self.tracker.invalid_records,
                records_duplicate=self.deduper.duplicates,
            )
        )
