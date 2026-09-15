"""Logging setup.

Two audiences are served here:

*   **Operators** get standard Python logging on stdout (JSON in production so a
    log shipper can parse it, human-readable text in development).
*   **End users** get the per-job timeline described in design document section
    14 -- short, safe, timestamped lines such as ``Fetching page 2``. Those are
    collected by :class:`JobLogCollector` and persisted with the job, so the
    frontend can show progress without ever exposing a stack trace.
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime
from typing import Any, Literal

from app.core.config import settings

LogLevel = Literal["info", "warning", "error"]

_RESERVED = frozenset(logging.LogRecord("", 0, "", 0, "", None, None).__dict__)


class JsonFormatter(logging.Formatter):
    """Render records as single-line JSON for production log shipping."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        # Anything passed via logger.info(..., extra={...}) rides along.
        for key, value in record.__dict__.items():
            if key not in _RESERVED and not key.startswith("_"):
                payload[key] = value

        return json.dumps(payload, default=str)


def setup_logging() -> None:
    """Configure the root logger. Safe to call more than once."""
    root = logging.getLogger()
    root.setLevel(settings.log_level.upper())

    for existing in list(root.handlers):
        root.removeHandler(existing)

    handler = logging.StreamHandler(sys.stdout)
    if settings.is_production:
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(
            logging.Formatter(
                "%(asctime)s  %(levelname)-8s %(name)s  %(message)s",
                datefmt="%H:%M:%S",
            )
        )
    root.addHandler(handler)

    # These libraries are chatty at INFO and drown out our own job timeline.
    for noisy in ("httpx", "httpcore", "urllib3", "asyncio"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)


class JobLogCollector:
    """Collects the user-facing event timeline for a single scraping job.

    Entries are capped so that a runaway job cannot grow the log without bound.
    Only messages written through this class are ever returned by the API.
    """

    MAX_ENTRIES = 500

    def __init__(self, job_id: str, *, logger: logging.Logger | None = None) -> None:
        self.job_id = job_id
        self._entries: list[dict[str, str]] = []
        self._truncated = False
        self._logger = logger or get_logger("webscrape.job")

    def log(self, message: str, level: LogLevel = "info") -> None:
        """Record one safe, user-visible timeline entry."""
        now = datetime.now(UTC)
        if len(self._entries) >= self.MAX_ENTRIES:
            if not self._truncated:
                self._truncated = True
                self._entries.append(
                    {
                        "timestamp": now.isoformat(),
                        "level": "warning",
                        "message": "Log truncated: too many entries for this job.",
                    }
                )
            return

        self._entries.append(
            {"timestamp": now.isoformat(), "level": level, "message": message}
        )
        self._logger.log(
            {"info": logging.INFO, "warning": logging.WARNING, "error": logging.ERROR}[level],
            message,
            extra={"job_id": self.job_id},
        )

    def info(self, message: str) -> None:
        self.log(message, "info")

    def warning(self, message: str) -> None:
        self.log(message, "warning")

    def error(self, message: str) -> None:
        self.log(message, "error")

    def exception(self, public_message: str, exc: BaseException) -> None:
        """Show the user a safe message; keep the traceback in the server log."""
        self.log(public_message, "error")
        self._logger.exception(
            "job failed: %s", public_message, extra={"job_id": self.job_id}
        )
        _ = exc  # the traceback is captured by logger.exception via sys.exc_info

    @property
    def entries(self) -> list[dict[str, str]]:
        return list(self._entries)
