"""End-to-end pipeline tests against mocked HTTP responses."""

from __future__ import annotations

import httpx
import pytest
import respx

from app.core.errors import FetchError, RobotsDisallowedError
from app.schemas.extraction import ExtractionConfig
from app.services import robots
from app.services.pipeline import ScrapePipeline

SHOP = "https://shop.example.com/shop"
PAGE_TEMPLATE = "https://shop.example.com/shop?page={page}"


@pytest.fixture(autouse=True)
def _clear_robots_cache():
    robots.robots_cache.clear()
    yield
    robots.robots_cache.clear()


def config_with(config: ExtractionConfig, **overrides) -> ExtractionConfig:
    """Re-validate a config with overrides applied.

    ``model_copy(update=...)`` skips validation, which would leave enum fields
    holding raw strings and silently break ``is`` comparisons. Round-tripping
    through ``model_validate`` is also the path the worker uses when it loads a
    configuration back out of the database.
    """
    return ExtractionConfig.model_validate({**config.model_dump(mode="json"), **overrides})


def build_pipeline(config, job_logger, **kwargs):
    return ScrapePipeline(
        target_url=kwargs.pop("target_url", SHOP),
        config=config,
        job_logger=job_logger,
        delay_seconds=0,
        respect_robots=kwargs.pop("respect_robots", False),
        **kwargs,
    )


@respx.mock
async def test_single_page_run(products_html, product_config, job_logger):
    respx.get(SHOP).mock(return_value=httpx.Response(200, html=products_html))

    result = await build_pipeline(product_config, job_logger).run()

    assert result.pages_fetched == 1
    assert result.records_found == 4
    assert result.records_valid == 4
    assert result.records_duplicate == 0

    first = result.records[0].data
    assert first["product_name"] == "Wireless Keyboard"
    assert first["price"] == pytest.approx(1299.99)
    assert first["rating"] == pytest.approx(4.8)
    assert first["availability"] is True


@respx.mock
async def test_pagination_and_deduplication(
    products_html, products_page2_html, product_config, job_logger
):
    """Page 2 repeats the keyboard; it must be counted once."""
    config = config_with(
        product_config,
        pagination={"mode": "url_pattern", "url_pattern": PAGE_TEMPLATE},
        dedupe_keys=["product_name"],
    )

    respx.get(PAGE_TEMPLATE.format(page=1)).mock(
        return_value=httpx.Response(200, html=products_html)
    )
    respx.get(PAGE_TEMPLATE.format(page=2)).mock(
        return_value=httpx.Response(200, html=products_page2_html)
    )

    pipeline = build_pipeline(
        config, job_logger, max_pages=2, target_url=PAGE_TEMPLATE.format(page=1)
    )
    result = await pipeline.run()

    assert result.pages_fetched == 2
    assert result.records_duplicate == 1  # the repeated Wireless Keyboard
    assert result.records_found == 6  # 4 + 3 kept - 1 duplicate

    names = [record.data["product_name"] for record in result.records]
    assert names.count("Wireless Keyboard") == 1
    assert "Monitor Arm" in names


@respx.mock
async def test_next_selector_pagination(
    products_html, products_page2_html, product_config, job_logger
):
    config = config_with(
        product_config,
        pagination={"mode": "next_selector", "next_selector": "li.next a"},
    )

    respx.get(SHOP).mock(return_value=httpx.Response(200, html=products_html))
    respx.get("https://shop.example.com/shop?page=2").mock(
        return_value=httpx.Response(200, html=products_page2_html)
    )

    result = await build_pipeline(config, job_logger, max_pages=3).run()

    # Page 2 has no next link, so the crawl stops there rather than at max_pages.
    assert result.pages_fetched == 2


@respx.mock
async def test_max_records_stops_the_crawl(products_html, product_config, job_logger):
    respx.get(SHOP).mock(return_value=httpx.Response(200, html=products_html))

    result = await build_pipeline(product_config, job_logger, max_records=2).run()

    assert len(result.records) == 2
    assert result.records_found == 2


@respx.mock
async def test_invalid_records_are_kept_and_flagged(
    products_page2_html, product_config, job_logger
):
    """A required field that is missing fails the record without dropping it."""
    config = product_config.model_copy(
        update={
            "fields": [
                field.model_copy(update={"required": field.name == "price"})
                for field in product_config.fields
            ]
        }
    )
    respx.get(SHOP).mock(return_value=httpx.Response(200, html=products_page2_html))

    result = await build_pipeline(config, job_logger).run()

    assert result.records_found == 3
    assert result.records_failed == 1  # "Cable Tray" has no price
    invalid = [record for record in result.records if not record.is_valid]
    assert invalid[0].data["product_name"] == "Cable Tray"
    assert any("required" in error for error in invalid[0].validation_errors)


@respx.mock
async def test_quality_and_selector_health_reports(
    products_page2_html, product_config, job_logger
):
    respx.get(SHOP).mock(return_value=httpx.Response(200, html=products_page2_html))

    result = await build_pipeline(product_config, job_logger).run()

    quality = result.quality_report
    assert 0 <= quality["score"] <= 100
    assert quality["grade"] in {"excellent", "good", "fair", "poor"}
    assert quality["totals"]["records_kept"] == 3

    health = result.selector_health
    assert health["overall"] in {"healthy", "degraded", "broken"}
    by_field = {entry["field"]: entry for entry in health["fields"]}
    # price matched 2 of 3 records on this page.
    assert by_field["price"]["hit_rate"] == pytest.approx(2 / 3, abs=0.01)
    assert by_field["product_name"]["hit_rate"] == 1.0


@respx.mock
async def test_broken_selector_is_reported_as_drift(products_html, job_logger):
    config = ExtractionConfig.model_validate(
        {
            "name": "drifted",
            "item_selector": ".product",
            "fields": [
                {"name": "product_name", "selector": ".product-title"},
                {"name": "price", "selector": ".price-was-renamed"},
            ],
            "render": "static",
        }
    )
    respx.get(SHOP).mock(return_value=httpx.Response(200, html=products_html))

    result = await build_pipeline(config, job_logger).run()

    by_field = {entry["field"]: entry for entry in result.selector_health["fields"]}
    assert by_field["price"]["status"] == "broken"
    assert result.selector_health["overall"] == "broken"
    assert any("out of date" in warning for warning in result.quality_report["warnings"])


@respx.mock
async def test_progress_callback_fires_per_page(
    products_html, products_page2_html, product_config, job_logger
):
    config = config_with(
        product_config,
        pagination={"mode": "url_pattern", "url_pattern": PAGE_TEMPLATE},
    )
    respx.get(PAGE_TEMPLATE.format(page=1)).mock(
        return_value=httpx.Response(200, html=products_html)
    )
    respx.get(PAGE_TEMPLATE.format(page=2)).mock(
        return_value=httpx.Response(200, html=products_page2_html)
    )

    updates = []
    pipeline = build_pipeline(
        config,
        job_logger,
        max_pages=2,
        target_url=PAGE_TEMPLATE.format(page=1),
        on_progress=updates.append,
    )
    await pipeline.run()

    assert [update.pages_fetched for update in updates] == [1, 2]
    assert updates[-1].records_found >= updates[0].records_found


@respx.mock
async def test_http_error_is_a_safe_failure(product_config, job_logger):
    respx.get(SHOP).mock(return_value=httpx.Response(503))

    with pytest.raises(FetchError) as exc_info:
        await build_pipeline(product_config, job_logger).run()

    # The user-facing message must not leak internals.
    assert "503" in exc_info.value.message
    assert "Traceback" not in exc_info.value.message


@respx.mock
async def test_robots_disallow_blocks_the_job(
    products_html, product_config, job_logger, monkeypatch
):
    from app.services import pipeline as pipeline_module

    monkeypatch.setattr(pipeline_module.settings, "respect_robots_txt", True)
    monkeypatch.setattr(robots.settings, "respect_robots_txt", True)

    respx.get("https://shop.example.com/robots.txt").mock(
        return_value=httpx.Response(
            200, text="User-agent: *\nDisallow: /shop\n", headers={"content-type": "text/plain"}
        )
    )
    respx.get(SHOP).mock(return_value=httpx.Response(200, html=products_html))

    pipeline = build_pipeline(product_config, job_logger, respect_robots=True)
    with pytest.raises(RobotsDisallowedError):
        await pipeline.run()


@respx.mock
async def test_missing_robots_txt_permits_crawling(
    products_html, product_config, job_logger, monkeypatch
):
    monkeypatch.setattr(robots.settings, "respect_robots_txt", True)

    respx.get("https://shop.example.com/robots.txt").mock(
        return_value=httpx.Response(404)
    )
    respx.get(SHOP).mock(return_value=httpx.Response(200, html=products_html))

    result = await build_pipeline(
        product_config, job_logger, respect_robots=True
    ).run()

    assert result.records_found == 4
    assert result.robots_report["allowed"] is True
    assert result.robots_report["has_robots_txt"] is False


@respx.mock
async def test_unreachable_robots_txt_refuses_to_crawl(
    products_html, product_config, job_logger, monkeypatch
):
    """RFC 9309: a 5xx on robots.txt means the site's wishes are unknown."""
    monkeypatch.setattr(robots.settings, "respect_robots_txt", True)

    respx.get("https://shop.example.com/robots.txt").mock(
        return_value=httpx.Response(500)
    )
    respx.get(SHOP).mock(return_value=httpx.Response(200, html=products_html))

    with pytest.raises(RobotsDisallowedError):
        await build_pipeline(product_config, job_logger, respect_robots=True).run()


@respx.mock
async def test_job_log_timeline_matches_the_design_document(
    products_html, product_config, job_logger
):
    respx.get(SHOP).mock(return_value=httpx.Response(200, html=products_html))

    await build_pipeline(product_config, job_logger).run()

    messages = [entry["message"] for entry in job_logger.entries]
    assert "Job started" in messages
    assert "Fetching page 1" in messages
    assert any(message.startswith("Extracted ") for message in messages)
    assert "Validation completed" in messages
    assert any(message.startswith("Job completed") for message in messages)


@respx.mock
async def test_cancellation_stops_before_fetching(product_config, job_logger):
    from app.services.pipeline import JobCancelledError

    respx.get(SHOP).mock(return_value=httpx.Response(200, html="<html></html>"))

    pipeline = build_pipeline(product_config, job_logger, should_cancel=lambda: True)
    with pytest.raises(JobCancelledError):
        await pipeline.run()
