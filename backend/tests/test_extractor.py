"""Extraction and structure-detection tests."""

from __future__ import annotations

import pytest

from app.core.errors import ExtractionError
from app.schemas.extraction import ExtractionConfig
from app.services.autodetect import autodetect_config, detection_to_config
from app.services.extractor import extract_records, parse_html

BASE = "https://shop.example.com/shop"


def test_extracts_every_item_on_the_page(products_html, product_config):
    outcome = extract_records(products_html, product_config, base_url=BASE)

    assert outcome.items_found == 4
    assert len(outcome.records) == 4
    assert outcome.records[0].values["product_name"] == "Wireless Keyboard"
    assert outcome.records[1].values["price"] == "€89,50"


def test_footer_noise_outside_the_item_selector_is_ignored(products_html, product_config):
    """The footer also has a .price, but it is not inside a .product."""
    outcome = extract_records(products_html, product_config, base_url=BASE)
    prices = [record.values["price"] for record in outcome.records]
    assert "Footer noise that is not a product" not in prices


def test_limit_caps_the_number_of_items(products_html, product_config):
    outcome = extract_records(products_html, product_config, base_url=BASE, limit=2)
    assert len(outcome.records) == 2


def test_empty_containers_are_skipped(products_page2_html, product_config):
    """Page 2 has an empty <li class="product"></li> that is not a record."""
    outcome = extract_records(products_page2_html, product_config, base_url=BASE)
    assert outcome.items_found == 4
    assert len(outcome.records) == 3


def test_field_hits_track_partial_matches(products_page2_html, product_config):
    outcome = extract_records(products_page2_html, product_config, base_url=BASE)
    # "Cable Tray" has no price or rating.
    assert outcome.field_hits["product_name"] == 3
    assert outcome.field_hits["price"] == 2
    assert outcome.field_hits["availability"] == 3


def test_relative_urls_are_resolved_against_the_page():
    config = ExtractionConfig.model_validate(
        {
            "name": "links",
            "item_selector": ".product",
            "fields": [
                {"name": "link", "selector": "a.product-link", "type": "url"},
                {"name": "image", "selector": "img.thumb", "type": "image"},
            ],
        }
    )
    html = (
        '<div class="product"><a class="product-link" href="/p/1">x</a>'
        '<img class="thumb" src="/img/1.jpg"></div>'
    )
    outcome = extract_records(html, config, base_url="https://shop.example.com/shop?page=2")

    assert outcome.records[0].values["link"] == "https://shop.example.com/p/1"
    assert outcome.records[0].values["image"] == "https://shop.example.com/img/1.jpg"


def test_attribute_extraction_and_scope_selector():
    config = ExtractionConfig.model_validate(
        {
            "name": "attrs",
            "item_selector": "article.card",
            "fields": [
                {
                    "name": "card_id",
                    "selector": ":scope",
                    "extract": "attribute",
                    "attribute": "data-id",
                },
                {
                    "name": "stars",
                    "selector": "p.star-rating",
                    "extract": "attribute",
                    "attribute": "class",
                    "type": "rating",
                },
            ],
        }
    )
    html = '<article class="card" data-id="sku-99"><p class="star-rating Four"></p></article>'
    outcome = extract_records(html, config, base_url=BASE)

    assert outcome.records[0].values["card_id"] == "sku-99"
    assert "Four" in outcome.records[0].values["stars"]


def test_lazy_loaded_images_fall_back_to_data_src(messy_html):
    config = ExtractionConfig.model_validate(
        {
            "name": "lazy",
            "item_selector": "div.row",
            "fields": [{"name": "pic", "selector": "img.pic", "type": "image"}],
        }
    )
    outcome = extract_records(messy_html, config, base_url="https://x.example/list")
    # The first row's src is a base64 placeholder; data-src holds the real image.
    assert outcome.records[0].values["pic"].endswith("/lazy/table.png")


def test_regex_narrows_an_extracted_value():
    config = ExtractionConfig.model_validate(
        {
            "name": "regex",
            "item_selector": ".item",
            "fields": [
                {
                    "name": "sku",
                    "selector": ".meta",
                    "regex": r"SKU:\s*([A-Z0-9-]+)",
                }
            ],
        }
    )
    html = '<div class="item"><span class="meta">SKU: AB-1234 / in stock</span></div>'
    outcome = extract_records(html, config, base_url=BASE)
    assert outcome.records[0].values["sku"] == "AB-1234"


def test_multiple_joins_every_match():
    config = ExtractionConfig.model_validate(
        {
            "name": "tags",
            "item_selector": ".quote",
            "fields": [
                {
                    "name": "tags",
                    "selector": "a.tag",
                    "multiple": True,
                    "separator": ", ",
                }
            ],
        }
    )
    html = (
        '<div class="quote"><a class="tag">a</a><a class="tag">b</a>'
        '<a class="tag">c</a></div>'
    )
    outcome = extract_records(html, config, base_url=BASE)
    assert outcome.records[0].values["tags"] == "a, b, c"


def test_item_selector_matching_nothing_raises(products_html):
    config = ExtractionConfig.model_validate(
        {
            "name": "nope",
            "item_selector": ".does-not-exist",
            "fields": [{"name": "x", "selector": ".product-title"}],
        }
    )
    with pytest.raises(ExtractionError, match="did not match"):
        extract_records(products_html, config, base_url=BASE)


def test_fields_matching_nothing_raises(products_html):
    config = ExtractionConfig.model_validate(
        {
            "name": "nope",
            "item_selector": ".product",
            "fields": [{"name": "x", "selector": ".nonsense-field"}],
        }
    )
    with pytest.raises(ExtractionError, match="none of the configured fields"):
        extract_records(products_html, config, base_url=BASE)


# --------------------------------------------------------------------------- #
# Inference and auto-detection
# --------------------------------------------------------------------------- #


def test_item_selector_is_inferred_when_omitted(products_html):
    """The minimal config from design document section 5 must work as written."""
    config = ExtractionConfig.model_validate(
        {
            "name": "Product Scraper",
            "fields": [
                {"name": "product_name", "selector": ".product-title"},
                {"name": "price", "selector": ".price"},
                {"name": "rating", "selector": ".rating"},
                {"name": "availability", "selector": ".availability"},
            ],
        }
    )
    outcome = extract_records(products_html, config, base_url=BASE)

    assert len(outcome.records) == 4
    assert outcome.records[0].values["product_name"] == "Wireless Keyboard"
    assert any("inferred" in warning for warning in outcome.warnings)


def test_autodetect_finds_the_product_list(products_html):
    detection = autodetect_config(products_html, base_url=BASE, max_fields=6)

    assert detection.items_found == 4
    assert detection.confidence > 0.3
    assert detection.fields

    config = detection_to_config(detection)
    outcome = extract_records(products_html, config, base_url=BASE)
    assert len(outcome.records) == 4


def test_autodetect_reports_nothing_on_a_page_with_no_list():
    detection = autodetect_config(
        "<html><body><h1>Just a heading</h1><p>and a paragraph</p></body></html>",
        base_url=BASE,
    )
    assert detection.items_found == 0
    assert detection.confidence == 0.0
    assert detection_to_config(detection) is None


def test_parse_html_survives_unclosed_tags(messy_html):
    soup = parse_html(messy_html)
    assert len(soup.select("div.row")) == 2
