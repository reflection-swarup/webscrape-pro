"""Normalisation tests, including the worked examples from the design document."""

from __future__ import annotations

import pytest

from app.schemas.extraction import ExtractionConfig, FieldConfig, FieldType
from app.services.cleaner import (
    clean_record,
    clean_text,
    to_boolean,
    to_date,
    to_email,
    to_integer,
    to_number,
    to_rating,
    to_url,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # The three examples given in design document section 6.
        ("$1,299.99", 1299.99),
        ("4.8 stars", 4.8),
        # Currency and separator conventions.
        ("£51.77", 51.77),
        ("1.299,99 EUR", 1299.99),
        ("1,299.99", 1299.99),
        ("1 299 SEK", 1299.0),
        ("12,5", 12.5),
        ("1.299.000", 1299000.0),
        ("-42", -42.0),
        ("0", 0.0),
    ],
)
def test_numbers_and_prices(raw, expected):
    value, error = to_number(raw)
    assert value == pytest.approx(expected)
    assert error is None


@pytest.mark.parametrize("raw", ["Free", "call us", "", "   "])
def test_unparseable_numbers_report_a_reason(raw):
    value, error = to_number(raw)
    assert value is None
    if raw.strip():
        assert error and raw in error


def test_whitespace_example_from_the_design_document():
    assert clean_text("  Product Name  ") == "Product Name"
    assert clean_text("  Wireless   Keyboard \n ") == "Wireless Keyboard"


def test_clean_text_normalises_unicode_and_invisibles():
    assert clean_text("Ｏｆｆｉｃｅ Chair") == "Office Chair"
    assert clean_text("Café​ Table") == "Café Table"
    assert clean_text("a\xa0b") == "a b"
    assert clean_text(None) is None
    assert clean_text("") is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("4.8 stars", 4.8),
        ("4,8/5", 4.8),
        ("Three", 3.0),
        ("star-rating Four", 4.0),
        ("85%", 4.25),
        ("8/10", 4.0),
        ("5", 5.0),
    ],
)
def test_ratings(raw, expected):
    value, error = to_rating(raw)
    assert value == pytest.approx(expected)
    assert error is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("In stock", True),
        ("In stock (22 available)", True),
        ("yes", True),
        ("Out of stock", False),
        ("unavailable", False),
        ("no", False),
    ],
)
def test_booleans(raw, expected):
    value, error = to_boolean(raw)
    assert value is expected
    assert error is None


def test_unrecognised_boolean_reports_a_reason():
    value, error = to_boolean("maybe later")
    assert value is None
    assert error


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("15 March 2024", "2024-03-15"),
        ("2024-03-15", "2024-03-15"),
        ("03/15/2024", "2024-03-15"),
        ("2024-03-15T10:30:00", "2024-03-15T10:30:00"),
    ],
)
def test_dates(raw, expected):
    value, error = to_date(raw)
    assert value == expected
    assert error is None


def test_unparseable_date_reports_a_reason():
    value, error = to_date("not a date")
    assert value is None
    assert error


def test_urls_and_emails():
    assert to_url("https://x.example/a") == ("https://x.example/a", None)
    assert to_url("//cdn.example/a.png")[0] == "https://cdn.example/a.png"
    assert to_url("/relative")[1] is not None  # flagged, but kept
    assert to_url("data:image/gif;base64,AAA")[0] is None

    assert to_email("MailTo:Foo@Example.COM ") == ("foo@example.com", None)
    assert to_email("nonsense")[0] is None


def test_integers_round_and_strip_noise():
    assert to_integer("1,234 reviews") == (1234, None)
    assert to_integer("4.6") == (5, None)


def test_clean_record_collects_per_field_errors():
    config = ExtractionConfig.model_validate(
        {
            "name": "mixed",
            "item_selector": ".x",
            "fields": [
                {"name": "title", "selector": ".t"},
                {"name": "price", "selector": ".p", "type": "price"},
                {"name": "when", "selector": ".d", "type": "date"},
            ],
        }
    )
    cleaned = clean_record(
        {"title": "  Some   Thing ", "price": "not a price", "when": "15 March 2024"},
        config,
    )

    assert cleaned.values["title"] == "Some Thing"
    assert cleaned.values["price"] is None
    assert cleaned.values["when"] == "2024-03-15"
    assert len(cleaned.conversion_errors) == 1
    assert cleaned.conversion_errors[0].startswith("price:")


def test_a_default_fills_a_missing_value_and_clears_the_error():
    field = FieldConfig(
        name="stock", selector=".s", type=FieldType.BOOLEAN, default=False
    )
    config = ExtractionConfig(name="c", item_selector=".x", fields=[field])

    cleaned = clean_record({"stock": "who knows"}, config)
    assert cleaned.values["stock"] is False
    assert cleaned.conversion_errors == []
