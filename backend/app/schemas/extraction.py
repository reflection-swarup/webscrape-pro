"""Extraction configuration schemas.

A configuration describes *what* to pull off a page and *how* to walk through
pagination. It is deliberately declarative and JSON-serialisable so it can be
saved, versioned, shared between jobs and round-tripped through the API.

The minimal form from design document section 5 stays valid::

    {
      "name": "Product Scraper",
      "fields": [
        {"name": "product_name", "selector": ".product-title"},
        {"name": "price", "selector": ".price"}
      ]
    }

Everything beyond ``name``/``selector`` has a sensible default.
"""

from __future__ import annotations

import enum
import re
from typing import Any

import soupsieve
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

FIELD_NAME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_]{0,63}$")

MAX_FIELDS = 40


class FieldType(str, enum.Enum):
    """Target type a raw string is normalised into (design document section 6)."""

    TEXT = "text"
    NUMBER = "number"
    PRICE = "price"
    RATING = "rating"
    INTEGER = "integer"
    BOOLEAN = "boolean"
    DATE = "date"
    URL = "url"
    IMAGE = "image"
    EMAIL = "email"


class ExtractFrom(str, enum.Enum):
    """Which part of the matched element holds the value."""

    TEXT = "text"
    HTML = "html"
    ATTRIBUTE = "attribute"


class RenderMode(str, enum.Enum):
    """How the page should be fetched."""

    STATIC = "static"  # HTTPX + BeautifulSoup only
    DYNAMIC = "dynamic"  # always render in Playwright
    AUTO = "auto"  # static first, re-render only if it comes back empty


class PaginationMode(str, enum.Enum):
    NONE = "none"
    NEXT_SELECTOR = "next_selector"  # follow a rel=next / ".next a" link
    URL_PATTERN = "url_pattern"  # https://site/items?p={page}
    QUERY_PARAM = "query_param"  # append ?page=N to the start URL


def _validate_css(selector: str, *, label: str) -> str:
    """Reject invalid CSS at configuration time rather than mid-job."""
    selector = selector.strip()
    if not selector:
        raise ValueError(f"{label} cannot be empty.")
    try:
        soupsieve.compile(selector)
    except Exception as exc:  # soupsieve raises SelectorSyntaxError and friends
        raise ValueError(f"{label} is not a valid CSS selector: {exc}") from exc
    return selector


class FieldConfig(BaseModel):
    """One column in the output dataset."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(description="Output column name, e.g. product_name")
    selector: str = Field(description="CSS selector, relative to the item container")
    type: FieldType = FieldType.TEXT
    extract: ExtractFrom = ExtractFrom.TEXT
    attribute: str | None = Field(
        default=None, description="Attribute to read when extract='attribute'"
    )
    required: bool = Field(
        default=False, description="A record missing this field fails validation"
    )
    default: Any = Field(default=None, description="Value used when nothing matches")
    regex: str | None = Field(
        default=None,
        description="Optional regex; group 1 (or the whole match) becomes the value",
    )
    multiple: bool = Field(
        default=False, description="Collect every match instead of only the first"
    )
    separator: str = Field(default=" | ", description="Join string when multiple=True")

    @field_validator("name")
    @classmethod
    def _check_name(cls, value: str) -> str:
        value = value.strip()
        if not FIELD_NAME_RE.match(value):
            raise ValueError(
                "Field names must start with a letter and contain only letters, "
                "digits and underscores (max 64 characters)."
            )
        return value

    @field_validator("selector")
    @classmethod
    def _check_selector(cls, value: str) -> str:
        return _validate_css(value, label="Field selector")

    @field_validator("regex")
    @classmethod
    def _check_regex(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            re.compile(value)
        except re.error as exc:
            raise ValueError(f"Invalid regular expression: {exc}") from exc
        return value

    @model_validator(mode="after")
    def _attribute_required(self) -> FieldConfig:
        if self.extract is ExtractFrom.ATTRIBUTE and not self.attribute:
            raise ValueError(
                "attribute must be set when extract is 'attribute' "
                "(for example attribute='href')."
            )
        # A link or image field is almost always read from an attribute; default
        # it rather than making every caller spell it out.
        if self.extract is ExtractFrom.TEXT and self.attribute is None:
            if self.type is FieldType.URL:
                self.extract, self.attribute = ExtractFrom.ATTRIBUTE, "href"
            elif self.type is FieldType.IMAGE:
                self.extract, self.attribute = ExtractFrom.ATTRIBUTE, "src"
        return self


class PaginationConfig(BaseModel):
    """How to reach page 2, 3, ... (design document section 4.5)."""

    model_config = ConfigDict(extra="forbid")

    mode: PaginationMode = PaginationMode.NONE
    next_selector: str | None = Field(
        default=None, description="CSS selector for the next-page link"
    )
    url_pattern: str | None = Field(
        default=None, description="URL template containing the literal {page}"
    )
    query_param: str = Field(default="page", description="Query parameter to increment")
    start_page: int = Field(default=1, ge=1, le=100_000)
    step: int = Field(default=1, ge=1, le=100)

    @field_validator("next_selector")
    @classmethod
    def _check_next_selector(cls, value: str | None) -> str | None:
        return None if value is None else _validate_css(value, label="next_selector")

    @model_validator(mode="after")
    def _check_mode_requirements(self) -> PaginationConfig:
        if self.mode is PaginationMode.NEXT_SELECTOR and not self.next_selector:
            raise ValueError("next_selector is required when mode is 'next_selector'.")
        if self.mode is PaginationMode.URL_PATTERN:
            if not self.url_pattern:
                raise ValueError("url_pattern is required when mode is 'url_pattern'.")
            if "{page}" not in self.url_pattern:
                raise ValueError("url_pattern must contain the placeholder {page}.")
        return self


class ExtractionConfig(BaseModel):
    """A complete, reusable extraction recipe."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(default="Untitled configuration", max_length=128)
    item_selector: str | None = Field(
        default=None,
        description=(
            "CSS selector for the repeating item container. When omitted it is "
            "inferred from the field selectors."
        ),
    )
    fields: list[FieldConfig] = Field(min_length=1, max_length=MAX_FIELDS)

    pagination: PaginationConfig = Field(default_factory=PaginationConfig)

    render: RenderMode = RenderMode.AUTO
    wait_for_selector: str | None = Field(
        default=None, description="In dynamic mode, wait for this selector before reading"
    )

    dedupe_keys: list[str] = Field(
        default_factory=list,
        description="Field names forming the dedupe key; empty means every field",
    )
    delay_seconds: float | None = Field(
        default=None, ge=0, le=30, description="Politeness delay between page requests"
    )

    @field_validator("item_selector")
    @classmethod
    def _check_item_selector(cls, value: str | None) -> str | None:
        return None if value is None else _validate_css(value, label="item_selector")

    @field_validator("wait_for_selector")
    @classmethod
    def _check_wait_selector(cls, value: str | None) -> str | None:
        return None if value is None else _validate_css(value, label="wait_for_selector")

    @model_validator(mode="after")
    def _check_field_consistency(self) -> ExtractionConfig:
        names = [field.name for field in self.fields]
        duplicates = {name for name in names if names.count(name) > 1}
        if duplicates:
            raise ValueError(
                f"Duplicate field names: {', '.join(sorted(duplicates))}."
            )

        unknown = set(self.dedupe_keys) - set(names)
        if unknown:
            raise ValueError(
                f"dedupe_keys refers to fields that are not defined: "
                f"{', '.join(sorted(unknown))}."
            )
        return self

    @property
    def field_names(self) -> list[str]:
        return [field.name for field in self.fields]

    def field_by_name(self, name: str) -> FieldConfig | None:
        return next((field for field in self.fields if field.name == name), None)
