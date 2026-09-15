"""Turning HTML into raw records.

The extractor is deliberately dumb about *meaning*: it locates the repeating
item container, pulls one raw string per configured field, and hands the result
to the cleaner. Type conversion lives in ``cleaner.py`` so that extraction stays
testable against fixture HTML with no normalisation rules in the way.

Field selectors are evaluated relative to the item container. The pseudo-class
``:scope`` refers to the container itself, which is how you read an attribute
off the item element (``{"selector": ":scope", "extract": "attribute",
"attribute": "href"}``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Tag

from app.core.errors import ExtractionError
from app.core.logging import get_logger
from app.schemas.extraction import ExtractFrom, ExtractionConfig, FieldConfig, FieldType

logger = get_logger(__name__)

# Types whose values are URLs and therefore need resolving against the page.
URL_FIELD_TYPES = frozenset({FieldType.URL, FieldType.IMAGE})

# Attributes that commonly hold a lazily-loaded image, tried in order.
LAZY_IMAGE_ATTRS = ("src", "data-src", "data-original", "data-lazy-src", "srcset")


@dataclass
class RawRecord:
    """One extracted item, before cleaning and validation."""

    values: dict[str, str | None]
    source_url: str
    page_number: int
    position: int

    @property
    def populated_fields(self) -> int:
        return sum(1 for value in self.values.values() if value not in (None, ""))


@dataclass
class ExtractionOutcome:
    records: list[RawRecord]
    item_selector: str
    items_found: int
    # Per-field count of items where the selector matched something non-empty.
    field_hits: dict[str, int] = dataclass_field(default_factory=dict)
    warnings: list[str] = dataclass_field(default_factory=list)


def parse_html(html: str) -> BeautifulSoup:
    """Parse with lxml, falling back to the stdlib parser on malformed input."""
    try:
        return BeautifulSoup(html, "lxml")
    except Exception:  # pragma: no cover - lxml is very tolerant
        logger.warning("lxml parser failed; falling back to html.parser")
        return BeautifulSoup(html, "html.parser")


def _first_attr(element: Tag, names: tuple[str, ...]) -> str | None:
    """First usable attribute value, skipping inline placeholders.

    Lazy-loading markup routinely ships a 1x1 base64 GIF in ``src`` and the real
    image in ``data-src``, so a ``data:`` value is treated as absent.
    """
    for name in names:
        value = element.get(name)
        if isinstance(value, list):  # e.g. class="a b" comes back as a list
            value = " ".join(value)
        if not value:
            continue

        text = str(value).strip()
        if name == "srcset":
            # "img-1x.jpg 1x, img-2x.jpg 2x" -> first candidate
            text = text.split(",")[0].strip().split(" ")[0]
        if text and not text.startswith("data:"):
            return text
    return None


def _read_element(element: Tag, field: FieldConfig) -> str | None:
    """Pull the raw string for one field out of one matched element."""
    if field.extract is ExtractFrom.HTML:
        return element.decode_contents().strip() or None

    if field.extract is ExtractFrom.ATTRIBUTE:
        attribute = field.attribute or "href"
        # Images are frequently lazy-loaded; look past a placeholder src.
        if field.type is FieldType.IMAGE and attribute == "src":
            return _first_attr(element, LAZY_IMAGE_ATTRS)
        value = element.get(attribute)
        if isinstance(value, list):
            value = " ".join(value)
        return str(value).strip() if value else None

    # ExtractFrom.TEXT -- collapse all whitespace so multi-line markup
    # ("<span>4.8</span>\n<small>stars</small>") reads as one tidy value.
    text = " ".join(element.get_text(" ", strip=True).split())
    return text or None


def _apply_regex(value: str | None, pattern: str | None) -> str | None:
    """Narrow a raw value with the field's optional regex."""
    if value is None or not pattern:
        return value
    match = re.search(pattern, value)
    if match is None:
        return None
    # Group 1 when the pattern defines one, else the whole match.
    return (match.group(1) if match.groups() else match.group(0)).strip() or None


def _resolve_urls(value: str | None, field: FieldConfig, base_url: str) -> str | None:
    if value is None or field.type not in URL_FIELD_TYPES:
        return value
    try:
        return urljoin(base_url, value)
    except ValueError:  # pragma: no cover - urljoin is very forgiving
        return value


def _select_within(container: Tag, selector: str) -> list[Tag]:
    """Run a field selector against an item container.

    ``select()`` only walks *descendants*, so a bare ``:scope`` would match
    nothing. It is resolved to the container itself, which is how a field reads
    an attribute off the item element.
    """
    stripped = selector.strip()
    if stripped == ":scope":
        return [container]
    return container.select(stripped)


def extract_field(container: Tag, field: FieldConfig, base_url: str) -> str | None:
    """Extract one field from one item container."""
    try:
        matches = _select_within(container, field.selector)
    except Exception as exc:
        # Selector syntax is validated at config time, so this means the
        # selector is valid but unsupported against this document.
        logger.warning("selector %r failed: %s", field.selector, exc)
        return None

    if not matches:
        return None

    if field.multiple:
        values = [
            resolved
            for element in matches
            if (
                resolved := _resolve_urls(
                    _apply_regex(_read_element(element, field), field.regex),
                    field,
                    base_url,
                )
            )
        ]
        return field.separator.join(values) if values else None

    value = _apply_regex(_read_element(matches[0], field), field.regex)
    return _resolve_urls(value, field, base_url)


def extract_records(
    html: str,
    config: ExtractionConfig,
    *,
    base_url: str,
    page_number: int = 1,
    limit: int | None = None,
) -> ExtractionOutcome:
    """Extract every item on one page.

    ``item_selector`` is used when supplied; otherwise it is inferred from the
    field selectors (see :mod:`app.services.autodetect`).
    """
    soup = parse_html(html)
    warnings: list[str] = []

    item_selector = config.item_selector
    if not item_selector:
        from app.services.autodetect import infer_item_selector

        item_selector = infer_item_selector(soup, config.fields)
        if item_selector:
            warnings.append(
                f"item_selector was not supplied; inferred {item_selector!r}."
            )

    if item_selector:
        containers = soup.select(item_selector)
    else:
        # No repeating container found: treat the page as a single record. This
        # is the right behaviour for detail pages (one product, one article).
        body = soup.body or soup
        containers = [body] if isinstance(body, Tag) else []
        item_selector = "body"
        warnings.append(
            "No repeating item container was found; the page was treated as a "
            "single record."
        )

    if not containers:
        raise ExtractionError(
            f"The item selector {item_selector!r} did not match anything on the page.",
            detail=f"0 containers for {item_selector!r} at {base_url}",
        )

    if limit is not None:
        containers = containers[:limit]

    field_hits = {field.name: 0 for field in config.fields}
    records: list[RawRecord] = []

    for position, container in enumerate(containers):
        values: dict[str, str | None] = {}
        for field in config.fields:
            value = extract_field(container, field, base_url)
            if value not in (None, ""):
                field_hits[field.name] += 1
            values[field.name] = value

        # An item where nothing at all matched is markup noise (an empty
        # wrapper, an ad slot), not a record the user wants in their export.
        if any(value not in (None, "") for value in values.values()):
            records.append(
                RawRecord(
                    values=values,
                    source_url=base_url,
                    page_number=page_number,
                    position=position,
                )
            )

    if not records:
        raise ExtractionError(
            "Items were found on the page but none of the configured fields matched. "
            "Check your field selectors.",
            detail=f"{len(containers)} containers, 0 populated records at {base_url}",
        )

    for name, hits in field_hits.items():
        if hits == 0:
            warnings.append(f"Field {name!r} matched nothing on this page.")

    return ExtractionOutcome(
        records=records,
        item_selector=item_selector,
        items_found=len(containers),
        field_hits=field_hits,
        warnings=warnings,
    )
