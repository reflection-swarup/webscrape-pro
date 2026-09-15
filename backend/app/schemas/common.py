"""Small shared schemas."""

from __future__ import annotations

import enum

from pydantic import BaseModel, Field


class ExportFormat(str, enum.Enum):
    CSV = "csv"
    XLSX = "xlsx"
    JSON = "json"

    @property
    def media_type(self) -> str:
        return {
            ExportFormat.CSV: "text/csv",
            ExportFormat.XLSX: (
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            ),
            ExportFormat.JSON: "application/json",
        }[self]

    @property
    def extension(self) -> str:
        return self.value


class ErrorResponse(BaseModel):
    """The only error shape the API ever returns.

    Note there is no ``traceback`` field by design (design document section 11).
    """

    code: str = Field(examples=["blocked_url"])
    message: str = Field(examples=["The submitted URL points to a network location..."])


class LimitsResponse(BaseModel):
    """The server's configured resource caps.

    Exposed so the frontend can size its inputs from the real configuration
    instead of hardcoding numbers that silently drift out of date when an
    operator raises a limit in the environment.
    """

    max_pages_per_job: int
    max_records_per_job: int
    max_job_duration_seconds: int
    max_response_bytes: int
    default_delay_seconds: float
    respect_robots_txt: bool
    user_agent: str


class HealthResponse(BaseModel):
    status: str = "ok"
    version: str
    environment: str
    database: str
    broker: str
