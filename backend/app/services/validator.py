"""Record validation (design document section 4.7).

Invalid records are **kept**, flagged with the reason they failed. A user whose
selector broke halfway through a site should see 40 valid rows and 60 rows
explaining what went wrong, not a silently short export.
"""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field as dataclass_field
from typing import Any

from app.schemas.extraction import ExtractionConfig, FieldType

# Ratings outside this range indicate the selector grabbed the wrong element
# (a review count, say) rather than the rating itself.
RATING_RANGE = (0.0, 5.0)


@dataclass
class ValidationResult:
    is_valid: bool
    errors: list[str] = dataclass_field(default_factory=list)


def validate_record(
    values: dict[str, Any],
    config: ExtractionConfig,
    *,
    conversion_errors: list[str] | None = None,
) -> ValidationResult:
    """Check one cleaned record against its configuration."""
    errors: list[str] = list(conversion_errors or [])

    for field in config.fields:
        value = values.get(field.name)

        if field.required and value in (None, "", []):
            errors.append(f"{field.name}: required field is missing")
            continue

        if value is None:
            continue

        if field.type is FieldType.RATING and isinstance(value, int | float):
            low, high = RATING_RANGE
            if not low <= float(value) <= high:
                errors.append(
                    f"{field.name}: rating {value} is outside the expected {low}-{high} range"
                )

        elif field.type is FieldType.PRICE and isinstance(value, int | float):
            if float(value) < 0:
                errors.append(f"{field.name}: price {value} is negative")

        elif field.type in {FieldType.URL, FieldType.IMAGE} and isinstance(value, str):
            if not value.startswith(("http://", "https://")):
                errors.append(f"{field.name}: {value!r} is not an absolute URL")

    # A row where every field is empty is not a record at all.
    if all(value in (None, "", []) for value in values.values()):
        errors.append("record is empty: no field produced a value")

    return ValidationResult(is_valid=not errors, errors=errors)
