"""Exporting a finished dataset as CSV, Excel or JSON (design document section 4.10).

Exports are generated on demand and streamed from memory rather than written to
disk. A finished job's rows already live in Postgres, so a stored file would be
a second copy to keep, secure and clean up.

CSV is written with a UTF-8 BOM. Excel on Windows -- where most Fiverr clients
open these files -- otherwise renders accented characters and currency symbols
as mojibake.
"""

from __future__ import annotations

import io
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import pandas as pd

from app.core.errors import WebScrapeError
from app.core.logging import get_logger
from app.schemas.common import ExportFormat

logger = get_logger(__name__)

# Excel refuses sheet names containing these, or longer than 31 characters.
_INVALID_SHEET_CHARS = re.compile(r"[\\/*?:\[\]]")

# A leading =, +, - or @ makes a spreadsheet treat the cell as a formula.
# Scraped text must never be executed by the client's spreadsheet application.
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


class ExportError(WebScrapeError):
    status_code = 500
    code = "export_failed"
    message = "The export file could not be generated."


@dataclass
class ExportResult:
    content: bytes
    filename: str
    media_type: str


def _safe_sheet_name(name: str) -> str:
    cleaned = _INVALID_SHEET_CHARS.sub("-", name).strip() or "Data"
    return cleaned[:31]


def _safe_filename(name: str, extension: str) -> str:
    """A download filename with no path syntax left in it."""
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", name)
    # Collapse dot runs so no ".." survives into a Content-Disposition header.
    slug = re.sub(r"\.{2,}", ".", slug).strip("-._") or "export"
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    return f"{slug[:60]}-{stamp}.{extension}"


def _neutralise_formula(value: Any) -> Any:
    """Prefix a leading formula character so spreadsheets treat it as text."""
    if isinstance(value, str) and value.startswith(_FORMULA_PREFIXES):
        return f"'{value}"
    return value


def build_dataframe(
    records: Sequence[dict[str, Any]], columns: Sequence[str] | None = None
) -> pd.DataFrame:
    """Build a DataFrame with a stable, configuration-driven column order."""
    frame = pd.DataFrame(list(records))

    if columns:
        # Keep configured columns in order, add any extras at the end, and
        # create missing ones so every export has the same shape.
        for column in columns:
            if column not in frame.columns:
                frame[column] = None
        extras = [column for column in frame.columns if column not in columns]
        frame = frame[[*columns, *extras]]

    return frame


def to_csv(frame: pd.DataFrame) -> bytes:
    sanitised = frame.map(_neutralise_formula)
    buffer = io.StringIO()
    sanitised.to_csv(buffer, index=False, lineterminator="\r\n")
    # utf-8-sig writes the BOM Excel needs to detect UTF-8.
    return buffer.getvalue().encode("utf-8-sig")


def to_xlsx(frame: pd.DataFrame, *, sheet_name: str = "Scraped Data") -> bytes:
    sanitised = frame.map(_neutralise_formula)
    buffer = io.BytesIO()
    try:
        with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
            sheet = _safe_sheet_name(sheet_name)
            sanitised.to_excel(writer, index=False, sheet_name=sheet)
            _autofit_columns(writer.sheets[sheet], sanitised)
    except Exception as exc:
        raise ExportError(detail=f"openpyxl failed: {exc}") from exc
    return buffer.getvalue()


def _autofit_columns(worksheet: Any, frame: pd.DataFrame) -> None:
    """Widen columns to fit their content, capped so one long cell cannot
    push the rest of the sheet off screen."""
    for index, column in enumerate(frame.columns, start=1):
        longest = max(
            [len(str(column))]
            + [len(str(value)) for value in frame[column].head(200) if value is not None]
        )
        letter = worksheet.cell(row=1, column=index).column_letter
        worksheet.column_dimensions[letter].width = min(max(longest + 2, 10), 60)


def to_json(
    records: Sequence[dict[str, Any]], *, metadata: dict[str, Any] | None = None
) -> bytes:
    """JSON export, wrapped with run metadata so the file is self-describing."""
    payload: dict[str, Any] = {
        "exported_at": datetime.now(UTC).isoformat(),
        "record_count": len(records),
    }
    if metadata:
        payload["job"] = metadata
    payload["records"] = list(records)
    return json.dumps(payload, indent=2, ensure_ascii=False, default=str).encode("utf-8")


def export_records(
    records: Sequence[dict[str, Any]],
    export_format: ExportFormat,
    *,
    columns: Sequence[str] | None = None,
    name: str = "webscrape-export",
    metadata: dict[str, Any] | None = None,
) -> ExportResult:
    """Render a dataset into the requested file format."""
    if export_format is ExportFormat.JSON:
        content = to_json(records, metadata=metadata)
    else:
        frame = build_dataframe(records, columns)
        content = (
            to_csv(frame)
            if export_format is ExportFormat.CSV
            else to_xlsx(frame, sheet_name=name)
        )

    logger.info(
        "generated %s export: %d records, %d bytes",
        export_format.value,
        len(records),
        len(content),
    )

    return ExportResult(
        content=content,
        filename=_safe_filename(name, export_format.extension),
        media_type=export_format.media_type,
    )
