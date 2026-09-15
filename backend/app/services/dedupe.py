"""Deduplication (design document section 4.8).

Paginated sites repeat rows constantly -- a "featured" item pinned to every
page, or a list that reshuffles between requests. The dedupe key is chosen in
descending order of stability:

1.  ``dedupe_keys`` from the configuration, when the user named them.
2.  A URL-typed field, which is usually the item's canonical permalink.
3.  Every field value, which is correct but brittle if one field is volatile.

Keys are hashed rather than stored verbatim so the index stays small and a
record containing personal data is not duplicated into a second column.
"""

from __future__ import annotations

import hashlib
import unicodedata
from typing import Any

from app.core.logging import get_logger
from app.schemas.extraction import ExtractionConfig, FieldType

logger = get_logger(__name__)


def resolve_dedupe_keys(config: ExtractionConfig) -> list[str]:
    """Pick the fields that identify a record."""
    if config.dedupe_keys:
        return list(config.dedupe_keys)

    url_fields = [
        field.name for field in config.fields if field.type is FieldType.URL
    ]
    if url_fields:
        return url_fields[:1]

    return config.field_names


def _normalise_for_key(value: Any) -> str:
    """Make equal-but-differently-written values hash identically."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        # 51.70 and 51.7 are the same price.
        return f"{value:.6g}"
    text = unicodedata.normalize("NFKC", str(value)).strip().lower()
    return " ".join(text.split())


def compute_hash(values: dict[str, Any], keys: list[str]) -> str:
    """Stable SHA-256 of a record's identifying fields."""
    parts = [f"{key}={_normalise_for_key(values.get(key))}" for key in sorted(keys)]
    payload = "".join(parts)  # unit separator cannot appear in scraped text
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class Deduplicator:
    """Tracks which records have already been seen within one job."""

    def __init__(self, config: ExtractionConfig) -> None:
        self.keys = resolve_dedupe_keys(config)
        self._seen: set[str] = set()
        self.duplicates = 0

    def key_description(self) -> str:
        return ", ".join(self.keys) if self.keys else "all fields"

    def check(self, values: dict[str, Any]) -> tuple[str, bool]:
        """Return ``(hash, is_duplicate)`` and remember the record."""
        digest = compute_hash(values, self.keys)
        if digest in self._seen:
            self.duplicates += 1
            return digest, True
        self._seen.add(digest)
        return digest, False

    @property
    def unique_count(self) -> int:
        return len(self._seen)
