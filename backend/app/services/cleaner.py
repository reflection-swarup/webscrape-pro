"""Normalisation: raw scraped strings into typed, comparable values.

This implements the transformations in design document section 6::

    "$1,299.99"        -> 1299.99
    "  Product Name  " -> "Product Name"
    "4.8 stars"        -> 4.8

Conversion never raises. A value that cannot be converted to its declared type
comes back as ``None`` together with a human-readable reason, which the
validator then turns into a per-record error. Losing one field should not lose
the whole record.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from datetime import date, datetime
from typing import Any

from dateutil import parser as date_parser

from app.schemas.extraction import ExtractionConfig, FieldConfig, FieldType

# Zero-width and layout characters that survive copy-paste and break equality.
_INVISIBLE_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\ufeff\u00ad]")
_WHITESPACE_RE = re.compile(r"\s+")

# Currency symbols and codes stripped before numeric parsing.
_CURRENCY_RE = re.compile(
    r"[$€£¥₹₽₩¢]|(?:\b(?:USD|EUR|GBP|INR|JPY|AUD|CAD|CHF|CNY|RUB|BRL|MXN)\b)",
    re.IGNORECASE,
)
_NUMERIC_RE = re.compile(r"-?\d[\d\s.,]*")

_TRUE_WORDS = frozenset(
    {"true", "yes", "y", "1", "in stock", "instock", "available", "on", "enabled"}
)
_FALSE_WORDS = frozenset(
    {"false", "no", "n", "0", "out of stock", "outofstock", "unavailable", "off", "disabled"}
)

# Written-out ratings, common in star-rating markup (class="star-rating Three").
_WORD_NUMBERS = {
    "zero": 0.0,
    "one": 1.0,
    "two": 2.0,
    "three": 3.0,
    "four": 4.0,
    "five": 5.0,
}

_RATING_NUMBER_RE = re.compile(r"(\d+(?:[.,]\d+)?)")


@dataclass
class CleanedRecord:
    """A record after normalisation."""

    values: dict[str, Any]
    conversion_errors: list[str] = dataclass_field(default_factory=list)


def clean_text(value: str | None) -> str | None:
    """Trim, collapse internal whitespace and normalise unicode."""
    if value is None:
        return None
    # NFKC folds full-width characters and odd ligatures into plain ASCII where
    # an equivalent exists, so "Ｐｒｏｄｕｃｔ" compares equal to "Product".
    text = unicodedata.normalize("NFKC", str(value))
    text = _INVISIBLE_RE.sub("", text)
    text = text.replace("\xa0", " ")
    text = _WHITESPACE_RE.sub(" ", text).strip()
    return text or None


def _parse_decimal_string(raw: str) -> float | None:
    """Parse a number written with either , or . as the decimal separator."""
    text = raw.replace(" ", "")
    if not text:
        return None

    has_comma, has_dot = "," in text, "." in text

    if has_comma and has_dot:
        # Whichever separator comes last is the decimal point:
        # "1,299.99" -> dot decimal;  "1.299,99" -> comma decimal.
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif has_comma:
        parts = text.split(",")
        # "1,299" and "1,299,000" are thousands-separated; "12,5" is a decimal.
        if len(parts) > 2 or (len(parts) == 2 and len(parts[1]) == 3):
            text = text.replace(",", "")
        else:
            text = text.replace(",", ".")
    elif has_dot:
        parts = text.split(".")
        # "1.299.000" can only be thousands separators.
        if len(parts) > 2:
            text = text.replace(".", "")

    try:
        return float(text)
    except ValueError:
        return None


def to_number(value: str | None) -> tuple[float | None, str | None]:
    """Extract a number from text such as ``"$1,299.99"`` or ``"1 299 kr"``."""
    text = clean_text(value)
    if text is None:
        return None, None

    stripped = _CURRENCY_RE.sub("", text).strip()
    match = _NUMERIC_RE.search(stripped)
    if match is None:
        return None, f"{text!r} does not contain a number"

    number = _parse_decimal_string(match.group(0))
    if number is None:
        return None, f"{text!r} could not be parsed as a number"

    # A trailing percent sign means the figure is already a percentage; keep the
    # number as written rather than silently dividing by 100.
    return number, None


def to_integer(value: str | None) -> tuple[int | None, str | None]:
    number, error = to_number(value)
    if number is None:
        return None, error
    return int(round(number)), None


def to_rating(value: str | None) -> tuple[float | None, str | None]:
    """Parse ``"4.8 stars"``, ``"4,8/5"`` or a written word such as ``"Three"``."""
    text = clean_text(value)
    if text is None:
        return None, None

    lowered = text.lower()
    for word, number in _WORD_NUMBERS.items():
        if re.search(rf"\b{word}\b", lowered):
            return number, None

    match = _RATING_NUMBER_RE.search(text)
    if match is None:
        return None, f"{text!r} does not contain a rating"

    rating = _parse_decimal_string(match.group(1))
    if rating is None:
        return None, f"{text!r} could not be parsed as a rating"

    # Rescale a percentage or a 10-point scale onto the usual 0-5 range only
    # when the source clearly says so; otherwise report the number as found.
    if "%" in text and 0 <= rating <= 100:
        return round(rating / 20, 2), None
    if "/10" in text.replace(" ", "") and 0 <= rating <= 10:
        return round(rating / 2, 2), None
    return rating, None


def to_boolean(value: str | None) -> tuple[bool | None, str | None]:
    text = clean_text(value)
    if text is None:
        return None, None
    lowered = text.lower()
    if lowered in _TRUE_WORDS:
        return True, None
    if lowered in _FALSE_WORDS:
        return False, None
    # Fall back to a substring check: "In stock (22 available)".
    if any(word in lowered for word in ("in stock", "available", "yes")):
        return True, None
    if any(word in lowered for word in ("out of stock", "unavailable", "sold out", "no")):
        return False, None
    return None, f"{text!r} is not a recognisable yes/no value"


def to_date(value: str | None) -> tuple[str | None, str | None]:
    """Parse a date into an ISO-8601 string (JSON has no date type)."""
    text = clean_text(value)
    if text is None:
        return None, None
    try:
        parsed = date_parser.parse(text, fuzzy=True)
    except (ValueError, OverflowError, date_parser.ParserError):
        return None, f"{text!r} could not be parsed as a date"

    if isinstance(parsed, datetime):
        # Midnight with no time in the source means it is a plain date.
        if parsed.time() == datetime.min.time() and not re.search(r"\d:\d", text):
            return parsed.date().isoformat(), None
        return parsed.isoformat(), None
    if isinstance(parsed, date):  # pragma: no cover - dateutil returns datetime
        return parsed.isoformat(), None
    return None, f"{text!r} could not be parsed as a date"


def to_url(value: str | None) -> tuple[str | None, str | None]:
    text = clean_text(value)
    if text is None:
        return None, None
    if text.startswith(("http://", "https://")):
        return text, None
    if text.startswith("//"):
        return f"https:{text}", None
    if text.startswith("data:"):
        return None, "inline data URLs are not stored"
    return text, f"{text!r} is not an absolute URL"


def to_email(value: str | None) -> tuple[str | None, str | None]:
    text = clean_text(value)
    if text is None:
        return None, None
    # Lowercase first: the prefix is often written "MailTo:" or "MAILTO:".
    text = text.lower().removeprefix("mailto:").strip()
    if re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", text, re.IGNORECASE):
        return text, None
    return None, f"{text!r} is not a valid email address"


_CONVERTERS = {
    FieldType.TEXT: lambda value: (clean_text(value), None),
    FieldType.NUMBER: to_number,
    FieldType.PRICE: to_number,
    FieldType.INTEGER: to_integer,
    FieldType.RATING: to_rating,
    FieldType.BOOLEAN: to_boolean,
    FieldType.DATE: to_date,
    FieldType.URL: to_url,
    FieldType.IMAGE: to_url,
    FieldType.EMAIL: to_email,
}


def clean_value(value: str | None, field: FieldConfig) -> tuple[Any, str | None]:
    """Normalise one field value, returning ``(value, error_or_None)``."""
    converter = _CONVERTERS.get(field.type, _CONVERTERS[FieldType.TEXT])
    cleaned, error = converter(value)

    if cleaned is None and field.default is not None:
        # An explicit default fills the gap and clears the conversion error:
        # the user has told us what a missing value means.
        return field.default, None

    return cleaned, error


def clean_record(
    raw_values: dict[str, str | None], config: ExtractionConfig
) -> CleanedRecord:
    """Normalise a whole record according to its configuration."""
    values: dict[str, Any] = {}
    errors: list[str] = []

    for field in config.fields:
        cleaned, error = clean_value(raw_values.get(field.name), field)
        values[field.name] = cleaned
        if error:
            errors.append(f"{field.name}: {error}")

    return CleanedRecord(values=values, conversion_errors=errors)
