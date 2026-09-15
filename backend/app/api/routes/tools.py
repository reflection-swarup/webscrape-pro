"""Interactive tools: auto-detect, dry-run preview and robots.txt check.

These are the endpoints that make the product usable by a client who does not
write CSS selectors. All three are synchronous and touch exactly one page, so
they answer in a couple of seconds and need no job row -- but they are the most
expensive endpoints per request, so they are rate limited more tightly than the
database reads.
"""

# NOTE: no `from __future__ import annotations` here. The @limiter.limit
# decorator wraps these handlers, and FastAPI would then resolve their
# stringised annotations against slowapi's module globals instead of this
# one, turning the request body into a query parameter.
from fastapi import APIRouter, Request

from app.api.deps import TOOLS_RATE_LIMIT, limiter
from app.core.errors import ExtractionError
from app.core.logging import get_logger
from app.core.security import validate_target_url
from app.schemas.common import ErrorResponse
from app.schemas.extraction import RenderMode
from app.schemas.scrape import (
    AutoDetectRequest,
    AutoDetectResponse,
    PreviewRequest,
    PreviewResponse,
    RobotsCheckRequest,
    RobotsCheckResponse,
)
from app.services import robots
from app.services.autodetect import autodetect_config, detection_to_config
from app.services.browser import render_once
from app.services.cleaner import clean_record
from app.services.extractor import extract_records
from app.services.fetcher import FetchResult, fetch_once

logger = get_logger(__name__)

router = APIRouter(prefix="/tools", tags=["tools"])

COMMON_ERRORS = {
    400: {"model": ErrorResponse, "description": "Invalid or blocked URL"},
    429: {"model": ErrorResponse, "description": "Rate limit exceeded"},
}


async def _get_page(url: str, *, render: bool, wait_for: str | None = None) -> FetchResult:
    """Fetch a single page for analysis, rendering only when asked."""
    validate_target_url(url)
    if render:
        return await render_once(url, wait_for_selector=wait_for)
    return await fetch_once(url)


@router.post(
    "/preview",
    response_model=PreviewResponse,
    summary="Dry-run a configuration against one page",
    responses=COMMON_ERRORS,
)
@limiter.limit(TOOLS_RATE_LIMIT)
async def preview_extraction(
    request: Request, payload: PreviewRequest
) -> PreviewResponse:
    """Extract a handful of records so selectors can be checked before a full run.

    This is the step that stops a client from queueing a 50-page job against a
    configuration that matches nothing.
    """
    config = payload.config
    verdict = await robots.check_url(payload.target_url)

    page = await _get_page(
        payload.target_url,
        render=config.render is RenderMode.DYNAMIC,
        wait_for=config.wait_for_selector,
    )

    warnings: list[str] = []

    try:
        outcome = extract_records(
            page.html,
            config,
            base_url=page.url,
            page_number=1,
            limit=payload.limit,
        )
    except ExtractionError as exc:
        if config.render is not RenderMode.AUTO:
            raise
        # Nothing in the static HTML: retry rendered, which is the usual fix.
        logger.info("preview falling back to rendering for %s", payload.target_url)
        page = await _get_page(
            payload.target_url, render=True, wait_for=config.wait_for_selector
        )
        warnings.append(
            "Nothing matched in the static HTML, so the page was rendered with "
            "JavaScript. Set render to 'dynamic' to skip this retry."
        )
        _ = exc
        outcome = extract_records(
            page.html, config, base_url=page.url, page_number=1, limit=payload.limit
        )

    records = [clean_record(raw.values, config).values for raw in outcome.records]
    sampled = len(outcome.records) or 1

    warnings.extend(outcome.warnings)
    if not verdict.allowed:
        warnings.append(
            "robots.txt disallows this URL. A full job against it will be refused."
        )

    return PreviewResponse(
        target_url=page.url,
        rendered_with="dynamic" if page.rendered else "static",
        item_selector=outcome.item_selector,
        items_found=outcome.items_found,
        records=records,
        field_hit_rate={
            name: round(hits / sampled, 3) for name, hits in outcome.field_hits.items()
        },
        warnings=warnings,
        robots_allowed=verdict.allowed,
    )


@router.post(
    "/autodetect",
    response_model=AutoDetectResponse,
    summary="Propose an extraction configuration from a URL",
    responses=COMMON_ERRORS,
)
@limiter.limit(TOOLS_RATE_LIMIT)
async def autodetect(request: Request, payload: AutoDetectRequest) -> AutoDetectResponse:
    """Analyse a page and suggest an item selector and fields.

    The result is a *suggestion*. Confirm it with ``/tools/preview`` before
    running a job against it.
    """
    page = await _get_page(payload.target_url, render=payload.render)

    detection = autodetect_config(
        page.html, base_url=page.url, max_fields=payload.max_fields
    )
    config = detection_to_config(detection)

    notes = list(detection.notes)
    samples: list[dict[str, object]] = []

    if config is not None:
        try:
            outcome = extract_records(
                page.html, config, base_url=page.url, page_number=1, limit=3
            )
            samples = [clean_record(raw.values, config).values for raw in outcome.records]
        except ExtractionError as exc:
            notes.append(
                "The proposed selectors did not produce sample records; "
                "adjust them manually."
            )
            logger.info("autodetect sample extraction failed: %s", exc.detail)

    if not payload.render and detection.items_found == 0:
        notes.append(
            "Try again with render=true if this site builds its content with "
            "JavaScript."
        )

    return AutoDetectResponse(
        target_url=page.url,
        confidence=detection.confidence,
        items_found=detection.items_found,
        suggested_config=config,
        sample_records=samples,
        notes=notes,
    )


@router.post(
    "/robots-check",
    response_model=RobotsCheckResponse,
    summary="Check a URL against its site's robots.txt",
    responses=COMMON_ERRORS,
)
@limiter.limit(TOOLS_RATE_LIMIT)
async def robots_check(
    request: Request, payload: RobotsCheckRequest
) -> RobotsCheckResponse:
    """Report whether this crawler is permitted to fetch a URL."""
    validate_target_url(payload.target_url)
    verdict = await robots.check_url(payload.target_url)

    return RobotsCheckResponse(
        target_url=payload.target_url,
        robots_url=verdict.robots_url,
        allowed=verdict.allowed,
        has_robots_txt=verdict.has_robots_txt,
        crawl_delay=verdict.crawl_delay,
        matched_rule=None,
        user_agent=robots.AGENT_TOKEN,
        note=verdict.note,
    )
