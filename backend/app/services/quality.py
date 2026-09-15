"""Data-quality scoring and selector-drift detection.

Two reports are produced at the end of every job:

**Quality report** -- how good is this dataset? Completeness per column, type
conversion success, duplicate rate, and a single 0-100 score so a client can see
at a glance whether the run is worth paying for.

**Selector health** -- did the *recipe* still fit the site? Each field records
how often its selector matched. A field that matched 100% last week and 0% today
means the site changed its markup, which is the single most common reason a
scraper silently starts returning empty columns. Surfacing it turns a silent
failure into an actionable warning.
"""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field as dataclass_field
from typing import Any

from app.schemas.extraction import ExtractionConfig

# A selector matching less often than this is reported as probably broken.
BROKEN_THRESHOLD = 0.10
DEGRADED_THRESHOLD = 0.60


@dataclass
class FieldStats:
    """Running counters for one field across a whole job."""

    name: str
    matched: int = 0  # selector found an element with content
    converted: int = 0  # value survived type conversion
    conversion_errors: int = 0

    def as_dict(self, total_records: int) -> dict[str, Any]:
        fill_rate = self.matched / total_records if total_records else 0.0
        return {
            "field": self.name,
            "matched": self.matched,
            "fill_rate": round(fill_rate, 4),
            "conversion_errors": self.conversion_errors,
            "status": _status_for(fill_rate),
        }


def _status_for(fill_rate: float) -> str:
    if fill_rate < BROKEN_THRESHOLD:
        return "broken"
    if fill_rate < DEGRADED_THRESHOLD:
        return "degraded"
    return "healthy"


@dataclass
class QualityTracker:
    """Accumulates per-field statistics while a job runs."""

    config: ExtractionConfig
    stats: dict[str, FieldStats] = dataclass_field(default_factory=dict)
    total_records: int = 0
    valid_records: int = 0
    invalid_records: int = 0
    duplicate_records: int = 0
    pages_fetched: int = 0

    def __post_init__(self) -> None:
        if not self.stats:
            self.stats = {
                field.name: FieldStats(name=field.name) for field in self.config.fields
            }

    def observe(
        self,
        values: dict[str, Any],
        *,
        is_valid: bool,
        conversion_errors: list[str],
    ) -> None:
        """Record one non-duplicate record."""
        self.total_records += 1
        if is_valid:
            self.valid_records += 1
        else:
            self.invalid_records += 1

        errored_fields = {error.split(":", 1)[0] for error in conversion_errors}

        for name, stat in self.stats.items():
            if values.get(name) not in (None, "", []):
                stat.matched += 1
                stat.converted += 1
            if name in errored_fields:
                stat.conversion_errors += 1

    def observe_duplicate(self) -> None:
        self.duplicate_records += 1

    # ------------------------------------------------------------------ #
    # Reports
    # ------------------------------------------------------------------ #

    def quality_report(self) -> dict[str, Any]:
        """The client-facing scorecard for this dataset."""
        total = self.total_records
        fields = [stat.as_dict(total) for stat in self.stats.values()]

        completeness = (
            sum(entry["fill_rate"] for entry in fields) / len(fields) if fields else 0.0
        )
        validity = self.valid_records / total if total else 0.0

        seen = total + self.duplicate_records
        uniqueness = total / seen if seen else 1.0

        # Completeness is weighted highest: a dataset full of empty cells is the
        # failure clients actually notice.
        score = round(100 * (0.5 * completeness + 0.3 * validity + 0.2 * uniqueness))

        return {
            "score": score,
            "grade": _grade(score),
            "completeness": round(completeness, 4),
            "validity": round(validity, 4),
            "uniqueness": round(uniqueness, 4),
            "totals": {
                "records_kept": total,
                "records_valid": self.valid_records,
                "records_invalid": self.invalid_records,
                "records_duplicate": self.duplicate_records,
                "pages_fetched": self.pages_fetched,
            },
            "fields": fields,
            "warnings": self._warnings(fields),
        }

    def selector_health(self) -> dict[str, Any]:
        """Per-selector hit rates, for drift detection across runs."""
        total = self.total_records
        entries = []
        for field in self.config.fields:
            stat = self.stats[field.name]
            fill_rate = stat.matched / total if total else 0.0
            entries.append(
                {
                    "field": field.name,
                    "selector": field.selector,
                    "hit_rate": round(fill_rate, 4),
                    "status": _status_for(fill_rate),
                }
            )

        broken = [entry for entry in entries if entry["status"] == "broken"]
        return {
            "item_selector_matched": self.total_records > 0,
            "fields": entries,
            "broken_count": len(broken),
            "overall": "broken" if broken else (
                "degraded"
                if any(entry["status"] == "degraded" for entry in entries)
                else "healthy"
            ),
        }

    def _warnings(self, fields: list[dict[str, Any]]) -> list[str]:
        warnings: list[str] = []

        for entry in fields:
            if entry["status"] == "broken":
                warnings.append(
                    f"Field '{entry['field']}' matched on {entry['fill_rate']:.0%} of "
                    "records. Its selector is probably out of date."
                )
            elif entry["status"] == "degraded":
                warnings.append(
                    f"Field '{entry['field']}' is missing on "
                    f"{1 - entry['fill_rate']:.0%} of records."
                )
            if entry["conversion_errors"]:
                warnings.append(
                    f"Field '{entry['field']}' failed type conversion "
                    f"{entry['conversion_errors']} time(s); check its declared type."
                )

        if self.total_records and self.invalid_records / self.total_records > 0.25:
            warnings.append(
                f"{self.invalid_records} of {self.total_records} records failed "
                "validation. Review the configuration before using this export."
            )

        if self.duplicate_records > self.total_records > 0:
            warnings.append(
                "More duplicates than unique records were found. The pagination "
                "settings may be re-fetching the same page."
            )

        return warnings


def _grade(score: int) -> str:
    if score >= 90:
        return "excellent"
    if score >= 75:
        return "good"
    if score >= 50:
        return "fair"
    return "poor"
