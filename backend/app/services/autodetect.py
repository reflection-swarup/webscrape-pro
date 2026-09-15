"""Structure detection: figuring out a page's shape without being told.

Two related jobs live here.

``infer_item_selector``
    The user gave field selectors but no ``item_selector``. We find the
    repeating container that best groups those fields into records. This is what
    keeps the minimal config from design document section 5 working as written.

``autodetect_config``
    The user gave *only a URL*. We look for the largest repeating sibling group
    on the page, treat it as the record list, and propose a field for each
    distinguishable piece of content inside it. The client gets a working
    configuration without ever writing a CSS selector.

Both are heuristics. They report a confidence score and are always presented to
the user as a *suggestion* to confirm via the preview endpoint, never applied
silently.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from dataclasses import field as dataclass_field

from bs4 import BeautifulSoup, Tag

from app.core.logging import get_logger
from app.schemas.extraction import (
    ExtractFrom,
    ExtractionConfig,
    FieldConfig,
    FieldType,
)

logger = get_logger(__name__)

# How far up the tree to look for an item container.
MAX_ANCESTOR_DEPTH = 8

# A repeating group needs at least this many siblings to look like a list.
MIN_REPEAT_COUNT = 3

# Classes that are generated per-render (hashes, utility soup) make brittle
# selectors, so they are excluded from generated selectors.
_DYNAMIC_CLASS_RE = re.compile(
    r"""
    ^(?:
        [a-z]{1,3}-?\d{3,}          # css-1x2y3z, e-123456
      | [0-9a-f]{6,}                 # hex hashes
      | .*\d{5,}.*                   # anything with a long number run
      | (?:ng|v|js|is|has)-.*        # framework/state hooks
      | (?:sc|css|emotion|jsx)-.*    # css-in-js
    )$
    """,
    re.VERBOSE | re.IGNORECASE,
)

# Structural wrappers that rarely make a good item container on their own.
_LAYOUT_TAGS = frozenset({"html", "body", "main", "header", "footer", "nav", "form"})

_PRICE_RE = re.compile(
    r"(?:[$€£¥₹]\s*\d[\d,.]*)|(?:\d[\d,.]*\s*(?:USD|EUR|GBP|INR|AUD|CAD)\b)",
    re.IGNORECASE,
)
_RATING_RE = re.compile(
    r"^\s*([0-5](?:[.,]\d)?)\s*(?:/\s*5|out of 5|stars?)\b", re.IGNORECASE
)
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$", re.IGNORECASE)
_NUMBER_RE = re.compile(r"^\s*-?\d[\d,]*(?:\.\d+)?\s*$")
_DATE_HINT_RE = re.compile(r"date|time|published|posted", re.IGNORECASE)
_PRICE_HINT_RE = re.compile(r"price|cost|amount|fee", re.IGNORECASE)
_RATING_HINT_RE = re.compile(r"rating|stars?|score|review", re.IGNORECASE)
_TITLE_HINT_RE = re.compile(r"title|name|heading|headline|product", re.IGNORECASE)

_IDENT_CLEAN_RE = re.compile(r"[^a-z0-9]+")


# --------------------------------------------------------------------------- #
# Selector helpers
# --------------------------------------------------------------------------- #


def stable_classes(element: Tag, limit: int = 3) -> list[str]:
    """Class names that are worth putting in a generated selector."""
    raw = element.get("class") or []
    if isinstance(raw, str):
        raw = raw.split()
    return [
        name
        for name in raw
        if name and not _DYNAMIC_CLASS_RE.match(name) and len(name) <= 40
    ][:limit]


def element_signature(element: Tag) -> str:
    """A stable identity for grouping sibling elements that look alike."""
    classes = stable_classes(element)
    return f"{element.name}.{'.'.join(sorted(classes))}" if classes else element.name


def css_escape_class(name: str) -> str:
    """Escape a class name for safe use in a CSS selector."""
    return re.sub(r"([^\w-])", r"\\\1", name)


def selector_for(element: Tag, *, with_parent: bool = False) -> str | None:
    """Build a readable CSS selector that matches ``element``."""
    if not isinstance(element, Tag) or element.name in {"[document]", "html"}:
        return None

    classes = stable_classes(element)
    base = element.name
    if classes:
        base += "".join(f".{css_escape_class(name)}" for name in classes)

    if not with_parent:
        return base

    parent = element.parent
    if isinstance(parent, Tag) and parent.name not in {"[document]", "html"}:
        parent_classes = stable_classes(parent, limit=2)
        if parent_classes:
            parent_sel = parent.name + "".join(
                f".{css_escape_class(name)}" for name in parent_classes
            )
            return f"{parent_sel} > {base}"
    return base


def _candidate_selectors(element: Tag) -> list[str]:
    """Selector candidates for one element, most specific first."""
    candidates = [
        selector_for(element, with_parent=True),
        selector_for(element, with_parent=False),
    ]
    seen: list[str] = []
    for candidate in candidates:
        if candidate and candidate not in seen:
            seen.append(candidate)
    return seen


# --------------------------------------------------------------------------- #
# Inferring an item container from known field selectors
# --------------------------------------------------------------------------- #


@dataclass
class _ContainerScore:
    selector: str
    container_count: int
    covered_containers: int  # containers holding "enough" of the fields
    avg_coverage: float
    depth: int

    def sort_key(self) -> tuple[float, int, float, int]:
        # More usable records first; then more records; then richer records;
        # then the tighter (deeper) container, which avoids selecting the
        # whole list as a single item.
        return (self.covered_containers, self.container_count, self.avg_coverage, self.depth)


def infer_item_selector(
    soup: BeautifulSoup, fields: list[FieldConfig]
) -> str | None:
    """Find the repeating container that best groups ``fields`` into records."""
    matches_by_field: dict[str, list[Tag]] = {}
    for field in fields:
        try:
            matches_by_field[field.name] = soup.select(field.selector)
        except Exception:  # pragma: no cover - selectors are pre-validated
            matches_by_field[field.name] = []

    anchor_name = max(
        matches_by_field, key=lambda name: len(matches_by_field[name]), default=None
    )
    if anchor_name is None or not matches_by_field[anchor_name]:
        logger.info("no field selector matched; cannot infer an item container")
        return None

    # A field must cover at least this share of the container's fields for the
    # container to count as a usable record.
    threshold = max(1, round(len(fields) * 0.6))

    candidates: dict[str, int] = {}
    for anchor in matches_by_field[anchor_name][:25]:
        node: Tag | None = anchor
        for depth in range(MAX_ANCESTOR_DEPTH):
            if not isinstance(node, Tag) or node.name in _LAYOUT_TAGS:
                break
            for selector in _candidate_selectors(node):
                candidates.setdefault(selector, depth)
            node = node.parent if isinstance(node.parent, Tag) else None

    scored: list[_ContainerScore] = []
    for selector, depth in candidates.items():
        try:
            containers = soup.select(selector)
        except Exception:
            continue
        if not containers or len(containers) > 2000:
            continue

        coverage: list[int] = []
        for container in containers[:60]:
            covered = sum(
                1
                for field in fields
                if _container_has_field(container, field)
            )
            coverage.append(covered)

        if not coverage:
            continue

        scored.append(
            _ContainerScore(
                selector=selector,
                container_count=len(containers),
                covered_containers=sum(1 for c in coverage if c >= threshold),
                avg_coverage=sum(coverage) / len(coverage),
                depth=depth,
            )
        )

    usable = [score for score in scored if score.covered_containers > 0]
    if not usable:
        return None

    best = max(usable, key=_ContainerScore.sort_key)
    logger.info(
        "inferred item selector %r (%d containers, %d usable)",
        best.selector,
        best.container_count,
        best.covered_containers,
    )
    return best.selector


def _container_has_field(container: Tag, field: FieldConfig) -> bool:
    selector = field.selector.strip()
    if selector == ":scope":
        # ":scope" always matches the container itself (see extractor).
        return True
    try:
        return bool(container.select(selector))
    except Exception:  # pragma: no cover
        return False


# --------------------------------------------------------------------------- #
# Proposing a whole configuration from a bare URL
# --------------------------------------------------------------------------- #


@dataclass
class DetectionResult:
    item_selector: str | None
    items_found: int
    confidence: float
    fields: list[FieldConfig] = dataclass_field(default_factory=list)
    notes: list[str] = dataclass_field(default_factory=list)


def _find_repeating_groups(soup: BeautifulSoup) -> list[tuple[str, list[Tag]]]:
    """Group sibling elements that share a signature, largest groups first."""
    groups: dict[tuple[int, str], list[Tag]] = defaultdict(list)

    for parent in soup.find_all(True):
        if not isinstance(parent, Tag):
            continue
        children = [child for child in parent.children if isinstance(child, Tag)]
        if len(children) < MIN_REPEAT_COUNT:
            continue
        for child in children:
            groups[(id(parent), element_signature(child))].append(child)

    ranked: list[tuple[float, str, list[Tag]]] = []
    for (_parent_id, signature), members in groups.items():
        if len(members) < MIN_REPEAT_COUNT:
            continue
        sample = members[0]
        selector = selector_for(sample, with_parent=True) or signature
        if not selector:
            continue

        # Prefer groups that carry real content and real structure, so a row of
        # nav links loses to a grid of product cards.
        text_lengths = [len(member.get_text(" ", strip=True)) for member in members[:20]]
        avg_text = sum(text_lengths) / len(text_lengths)
        avg_children = sum(
            len(list(member.find_all(True))[:40]) for member in members[:20]
        ) / min(len(members), 20)

        if avg_text < 12 or avg_children < 2:
            continue

        score = len(members) * min(avg_text, 400) * min(avg_children, 25)
        ranked.append((score, selector, members))

    ranked.sort(key=lambda entry: entry[0], reverse=True)
    return [(selector, members) for _score, selector, members in ranked[:8]]


def _guess_type(value: str, hint: str) -> FieldType:
    value = value.strip()
    if _PRICE_RE.search(value) or (_PRICE_HINT_RE.search(hint) and _NUMBER_RE.search(value)):
        return FieldType.PRICE
    if _RATING_RE.match(value) or _RATING_HINT_RE.search(hint):
        return FieldType.RATING
    if _EMAIL_RE.match(value):
        return FieldType.EMAIL
    if _DATE_HINT_RE.search(hint):
        return FieldType.DATE
    if _NUMBER_RE.match(value):
        return FieldType.NUMBER
    return FieldType.TEXT


# Readable names for elements that carry no useful class to name them after.
_TAG_HINTS = {
    "h1": "title",
    "h2": "title",
    "h3": "title",
    "h4": "title",
    "h5": "title",
    "h6": "title",
    "a": "link",
    "img": "image",
    "time": "date",
    "address": "address",
}


def _hint_for(tag_name: str, classes: list[str]) -> str:
    """What to name a field after: its class, or a sensible name for its tag."""
    return " ".join(classes) or _TAG_HINTS.get(tag_name, tag_name)


def _drop_wrapper_fields(
    stats: dict[str, dict[str, object]],
) -> dict[str, dict[str, object]]:
    """Remove candidates that merely wrap other candidates.

    A card's outer ``<article>`` matches every field's text at once, producing a
    useless column like ``"Book Title £51.77 In stock Add to basket"``. Such a
    candidate is recognised by its example value containing two or more other
    candidates' values, and dropped in favour of the specific ones.
    """
    examples = {
        selector: str(entry["example"]).strip()
        for selector, entry in stats.items()
        if str(entry["example"]).strip()
    }

    wrappers: set[str] = set()
    for selector, value in examples.items():
        contained = sum(
            1
            for other, other_value in examples.items()
            if other != selector
            and len(other_value) >= 3
            and len(other_value) < len(value)
            and other_value in value
        )
        if contained >= 2:
            wrappers.add(selector)

    return {
        selector: entry for selector, entry in stats.items() if selector not in wrappers
    }


def _field_name_from(hint: str, tag_name: str, used: set[str]) -> str:
    """Derive a readable, unique, valid field name."""
    base = _IDENT_CLEAN_RE.sub("_", hint.lower()).strip("_")
    # Drop noise words that appear in almost every class name.
    parts = [p for p in base.split("_") if p and p not in {"item", "wrapper", "inner", "col"}]
    base = "_".join(parts) or tag_name

    if not base or not base[0].isalpha():
        base = f"field_{base}".strip("_")
    base = base[:48]

    name, counter = base, 2
    while name in used:
        name = f"{base}_{counter}"
        counter += 1
    used.add(name)
    return name


def _propose_fields(members: list[Tag], max_fields: int) -> list[FieldConfig]:
    """Propose one field per distinguishable piece of content inside an item."""
    sample = members[: min(len(members), 12)]
    # selector -> how many sample items it matched, plus an example value
    stats: dict[str, dict[str, object]] = {}

    for member in sample:
        seen_here: set[str] = set()
        for node in member.find_all(True):
            if not isinstance(node, Tag) or node.name in {"script", "style", "br"}:
                continue

            classes = stable_classes(node)
            if node.name == "img":
                selector, extract, attribute = "img", ExtractFrom.ATTRIBUTE, "src"
            elif node.name in {"h1", "h2", "h3", "h4", "h5", "h6"} and not classes:
                selector, extract, attribute = node.name, ExtractFrom.TEXT, None
            elif node.name == "time":
                selector, extract, attribute = "time", ExtractFrom.TEXT, None
            elif classes:
                selector = node.name + "".join(
                    f".{css_escape_class(name)}" for name in classes
                )
                extract, attribute = ExtractFrom.TEXT, None
            else:
                continue

            if selector in seen_here:
                continue
            seen_here.add(selector)

            if node.name == "img":
                value = node.get("src") or node.get("data-src") or ""
            else:
                value = node.get_text(" ", strip=True)
            value = str(value).strip()
            if not value and node.name != "img":
                continue

            entry = stats.setdefault(
                selector,
                {
                    "hits": 0,
                    "example": value,
                    "tag": node.name,
                    "hint": _hint_for(node.name, classes),
                    "extract": extract,
                    "attribute": attribute,
                    "values": [],
                },
            )
            entry["hits"] = int(entry["hits"]) + 1
            values = entry["values"]
            assert isinstance(values, list)
            values.append(value)

    stats = _drop_wrapper_fields(stats)

    # Keep selectors that appear in most items and whose values actually vary:
    # a label repeated identically on every card ("Add to cart") is not data.
    min_hits = max(2, round(len(sample) * 0.6))
    usable: list[tuple[float, FieldConfig]] = []
    used_names: set[str] = set()

    for selector, entry in stats.items():
        hits = int(entry["hits"])
        if hits < min_hits:
            continue
        values = [str(value) for value in entry["values"] if str(value)]  # type: ignore[union-attr]
        distinct = len(set(values))
        if distinct <= 1 and len(values) > 2:
            continue

        hint = str(entry["hint"])
        example = str(entry["example"])
        tag_name = str(entry["tag"])
        extract = entry["extract"]
        assert isinstance(extract, ExtractFrom)

        if tag_name == "img":
            field_type = FieldType.IMAGE
        elif tag_name == "a" and not example:
            field_type = FieldType.URL
        else:
            field_type = _guess_type(example, hint)

        field = FieldConfig(
            name=_field_name_from(hint, tag_name, used_names),
            selector=selector,
            type=field_type,
            extract=extract,
            attribute=entry["attribute"],  # type: ignore[arg-type]
        )

        # Rank: coverage first, then how much the values vary, with a nudge for
        # things that look like a title so the first column is meaningful.
        variety = distinct / max(len(values), 1)
        bonus = 0.4 if _TITLE_HINT_RE.search(hint) or tag_name.startswith("h") else 0.0
        usable.append((hits / len(sample) + variety + bonus, field))

    usable.sort(key=lambda entry: entry[0], reverse=True)
    return [field for _score, field in usable[:max_fields]]


def autodetect_config(
    html: str,
    *,
    base_url: str,
    max_fields: int = 8,
) -> DetectionResult:
    """Propose a complete extraction configuration from a page's HTML."""
    from app.services.extractor import parse_html

    soup = parse_html(html)
    notes: list[str] = []

    groups = _find_repeating_groups(soup)
    if not groups:
        return DetectionResult(
            item_selector=None,
            items_found=0,
            confidence=0.0,
            notes=[
                "No repeating item structure was found. The page may be a detail "
                "page, or its content may be rendered by JavaScript -- try again "
                "with rendering enabled."
            ],
        )

    item_selector, members = groups[0]
    fields = _propose_fields(members, max_fields)

    if not fields:
        return DetectionResult(
            item_selector=item_selector,
            items_found=len(members),
            confidence=0.2,
            notes=[
                f"Found {len(members)} repeating items but could not identify "
                "distinct fields inside them. Add selectors manually."
            ],
        )

    # Confidence blends how many items repeat with how many fields we recovered.
    repeat_confidence = min(len(members) / 20, 1.0)
    field_confidence = min(len(fields) / 4, 1.0)
    confidence = round(0.5 * repeat_confidence + 0.5 * field_confidence, 2)

    notes.append(f"Detected {len(members)} repeating items matching {item_selector!r}.")
    notes.append(f"Proposed {len(fields)} fields. Run a preview to confirm them.")
    if len(groups) > 1:
        notes.append(
            f"{len(groups) - 1} other repeating structure(s) were found; if this "
            "is the wrong list, set item_selector manually."
        )

    return DetectionResult(
        item_selector=item_selector,
        items_found=len(members),
        confidence=confidence,
        fields=fields,
        notes=notes,
    )


def detection_to_config(
    detection: DetectionResult, *, name: str = "Auto-detected configuration"
) -> ExtractionConfig | None:
    """Convert a detection result into a runnable configuration."""
    if not detection.fields or not detection.item_selector:
        return None
    return ExtractionConfig(
        name=name,
        item_selector=detection.item_selector,
        fields=detection.fields,
    )
