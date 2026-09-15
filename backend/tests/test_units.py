"""Focused tests for deduplication, validation, pagination and export."""

from __future__ import annotations

import io

import pytest
from bs4 import BeautifulSoup
from openpyxl import load_workbook

from app.schemas.common import ExportFormat
from app.schemas.extraction import ExtractionConfig, PaginationConfig
from app.services.dedupe import Deduplicator, compute_hash, resolve_dedupe_keys
from app.services.exporter import build_dataframe, export_records, to_csv
from app.services.paginator import Paginator
from app.services.validator import validate_record

# --------------------------------------------------------------------------- #
# Deduplication
# --------------------------------------------------------------------------- #


def config_for(fields, **extra) -> ExtractionConfig:
    return ExtractionConfig.model_validate(
        {"name": "c", "item_selector": ".x", "fields": fields, **extra}
    )


def test_dedupe_prefers_explicit_keys():
    config = config_for(
        [{"name": "sku", "selector": ".s"}, {"name": "title", "selector": ".t"}],
        dedupe_keys=["sku"],
    )
    assert resolve_dedupe_keys(config) == ["sku"]


def test_dedupe_falls_back_to_a_url_field():
    """A permalink is the most stable identifier a scraped page offers."""
    config = config_for(
        [
            {"name": "title", "selector": ".t"},
            {"name": "link", "selector": "a", "type": "url"},
        ]
    )
    assert resolve_dedupe_keys(config) == ["link"]


def test_dedupe_falls_back_to_every_field():
    config = config_for(
        [{"name": "a", "selector": ".a"}, {"name": "b", "selector": ".b"}]
    )
    assert resolve_dedupe_keys(config) == ["a", "b"]


def test_equal_values_written_differently_hash_the_same():
    keys = ["name", "price"]
    assert compute_hash({"name": "  Widget ", "price": 51.70}, keys) == compute_hash(
        {"name": "widget", "price": 51.7}, keys
    )


def test_deduplicator_first_occurrence_is_kept():
    config = config_for([{"name": "sku", "selector": ".s"}], dedupe_keys=["sku"])
    deduper = Deduplicator(config)

    _, first = deduper.check({"sku": "A"})
    _, second = deduper.check({"sku": "A"})
    _, other = deduper.check({"sku": "B"})

    assert (first, second, other) == (False, True, False)
    assert deduper.duplicates == 1
    assert deduper.unique_count == 2


def test_differing_non_key_fields_still_count_as_duplicates():
    config = config_for(
        [{"name": "sku", "selector": ".s"}, {"name": "price", "selector": ".p"}],
        dedupe_keys=["sku"],
    )
    deduper = Deduplicator(config)

    deduper.check({"sku": "A", "price": 10})
    _, is_duplicate = deduper.check({"sku": "A", "price": 99})
    assert is_duplicate


# --------------------------------------------------------------------------- #
# Validation
# --------------------------------------------------------------------------- #


def test_required_field_missing_fails_the_record():
    config = config_for([{"name": "title", "selector": ".t", "required": True}])
    result = validate_record({"title": None}, config)

    assert result.is_valid is False
    assert "required" in result.errors[0]


def test_out_of_range_rating_is_flagged():
    config = config_for([{"name": "rating", "selector": ".r", "type": "rating"}])
    assert validate_record({"rating": 9.5}, config).is_valid is False
    assert validate_record({"rating": 4.5}, config).is_valid is True


def test_negative_price_is_flagged():
    config = config_for([{"name": "price", "selector": ".p", "type": "price"}])
    assert validate_record({"price": -1}, config).is_valid is False


def test_relative_url_is_flagged():
    config = config_for([{"name": "link", "selector": "a", "type": "url"}])
    assert validate_record({"link": "/relative"}, config).is_valid is False
    assert validate_record({"link": "https://x.example/a"}, config).is_valid is True


def test_entirely_empty_record_is_invalid():
    config = config_for([{"name": "a", "selector": ".a"}, {"name": "b", "selector": ".b"}])
    result = validate_record({"a": None, "b": None}, config)

    assert result.is_valid is False
    assert any("empty" in error for error in result.errors)


def test_conversion_errors_are_carried_into_validation():
    config = config_for([{"name": "price", "selector": ".p", "type": "price"}])
    result = validate_record(
        {"price": None}, config, conversion_errors=["price: 'Free' is not a number"]
    )
    assert result.is_valid is False
    assert result.errors[0].startswith("price:")


# --------------------------------------------------------------------------- #
# Pagination
# --------------------------------------------------------------------------- #


START = "https://shop.example.com/list"


def paginator_for(**pagination) -> Paginator:
    return Paginator(
        start_url=START,
        config=PaginationConfig.model_validate(pagination),
        max_pages=5,
    )


def test_url_pattern_pagination():
    paginator = paginator_for(
        mode="url_pattern", url_pattern="https://shop.example.com/list/p{page}"
    )
    assert (
        paginator.next_url(page_index=1, soup=None, current_url=START)
        == "https://shop.example.com/list/p2"
    )


def test_query_param_pagination_replaces_an_existing_value():
    paginator = Paginator(
        start_url="https://shop.example.com/list?page=1&sort=asc",
        config=PaginationConfig.model_validate({"mode": "query_param"}),
        max_pages=5,
    )
    nxt = paginator.next_url(page_index=1, soup=None, current_url=START)
    assert "page=2" in nxt and "sort=asc" in nxt and "page=1" not in nxt


def test_next_selector_reads_the_link_and_resolves_it():
    paginator = paginator_for(mode="next_selector", next_selector="li.next a")
    soup = BeautifulSoup('<li class="next"><a href="?page=2">Next</a></li>', "lxml")

    assert (
        paginator.next_url(page_index=1, soup=soup, current_url=START)
        == "https://shop.example.com/list?page=2"
    )


def test_next_selector_accepts_a_wrapper_around_the_link():
    paginator = paginator_for(mode="next_selector", next_selector="li.next")
    soup = BeautifulSoup('<li class="next"><a href="/p/2">Next</a></li>', "lxml")

    assert paginator.next_url(page_index=1, soup=soup, current_url=START).endswith("/p/2")


def test_pagination_stops_at_max_pages():
    paginator = Paginator(
        start_url=START,
        config=PaginationConfig.model_validate(
            {"mode": "url_pattern", "url_pattern": "https://shop.example.com/p{page}"}
        ),
        max_pages=2,
    )
    assert paginator.next_url(page_index=1, soup=None, current_url=START) is not None
    assert paginator.next_url(page_index=2, soup=None, current_url=START) is None


def test_pagination_refuses_to_leave_the_site():
    paginator = paginator_for(mode="next_selector", next_selector="a.next")
    soup = BeautifulSoup('<a class="next" href="https://evil.example/2">Next</a>', "lxml")

    assert paginator.next_url(page_index=1, soup=soup, current_url=START) is None


def test_pagination_stops_on_a_url_already_visited():
    """A 'next' link pointing back at page 1 must end the crawl, not loop."""
    paginator = paginator_for(mode="next_selector", next_selector="a.next")
    soup = BeautifulSoup(f'<a class="next" href="{START}">Next</a>', "lxml")

    assert paginator.next_url(page_index=1, soup=soup, current_url=START) is None


@pytest.mark.parametrize("href", ["#", "javascript:void(0)", "mailto:a@b.co", ""])
def test_non_navigational_next_links_are_ignored(href):
    paginator = paginator_for(mode="next_selector", next_selector="a.next")
    soup = BeautifulSoup(f'<a class="next" href="{href}">Next</a>', "lxml")

    assert paginator.next_url(page_index=1, soup=soup, current_url=START) is None


def test_pagination_disabled_by_default():
    assert paginator_for(mode="none").enabled is False


# --------------------------------------------------------------------------- #
# Export
# --------------------------------------------------------------------------- #

RECORDS = [
    {"name": "Widget", "price": 9.99},
    {"name": "Gadget", "price": 19.5},
]


def test_columns_follow_the_configuration_order():
    frame = build_dataframe(RECORDS, ["price", "name"])
    assert list(frame.columns) == ["price", "name"]


def test_missing_columns_are_created_so_exports_keep_their_shape():
    frame = build_dataframe([{"name": "x"}], ["name", "price", "rating"])
    assert list(frame.columns) == ["name", "price", "rating"]
    assert frame["price"].isna().all()


@pytest.mark.parametrize(
    "dangerous",
    ["=cmd|'/c calc'!A1", "+1+1", "-1+1", "@SUM(A1)"],
)
def test_csv_export_neutralises_spreadsheet_formulas(dangerous):
    """Scraped text must never execute when a client opens the export."""
    csv_bytes = to_csv(build_dataframe([{"name": dangerous}], ["name"]))
    cell = csv_bytes.decode("utf-8-sig").splitlines()[1].lstrip('"')

    # The payload is still readable as text, but the leading apostrophe stops
    # Excel and Sheets from evaluating it as a formula.
    assert cell.startswith("'")
    assert not cell.startswith(("=", "+", "-", "@"))


def test_csv_has_a_bom_so_excel_reads_utf8():
    csv_bytes = to_csv(build_dataframe([{"name": "Café £5"}], ["name"]))
    assert csv_bytes.startswith(b"\xef\xbb\xbf")
    assert "Café £5" in csv_bytes.decode("utf-8-sig")


def test_xlsx_export_sets_readable_column_widths():
    result = export_records(RECORDS, ExportFormat.XLSX, columns=["name", "price"])
    sheet = load_workbook(io.BytesIO(result.content)).active

    assert sheet["A1"].value == "name"
    assert sheet.column_dimensions["A"].width >= 10


def test_export_filenames_are_safe_and_timestamped():
    result = export_records(RECORDS, ExportFormat.CSV, name="books.toscrape.com/../x")

    assert "/" not in result.filename
    assert ".." not in result.filename
    assert result.filename.endswith(".csv")


def test_long_sheet_names_are_truncated_for_excel():
    result = export_records(RECORDS, ExportFormat.XLSX, name="x" * 60)
    sheet = load_workbook(io.BytesIO(result.content)).active
    assert len(sheet.title) <= 31
