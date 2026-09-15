"""Declarative base and shared column types.

The application runs on PostgreSQL, but the test-suite runs on in-memory SQLite
so the core pipeline can be tested without a database container. Column types
are therefore declared as portable variants: ``JSONB`` on PostgreSQL, plain
``JSON`` elsewhere.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import JSON, DateTime, Uuid, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# JSONB where available (indexable, typed), JSON on SQLite for tests.
JSONType = JSON().with_variant(JSONB(), "postgresql")

# Timezone-aware timestamps everywhere; naive datetimes cause silent bugs when a
# worker and the API run in different timezones.
TimestampType = DateTime(timezone=True)


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    """Base class for all ORM models."""


class UUIDPrimaryKeyMixin:
    """A client-generatable UUID primary key.

    UUIDs are used instead of serial integers so a job ID can be handed to an
    untrusted frontend without leaking how many jobs the platform has run.
    """

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )


class TimestampMixin:
    """``created_at`` / ``updated_at`` maintained by the database."""

    created_at: Mapped[datetime] = mapped_column(
        TimestampType, nullable=False, default=utcnow, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        TimestampType,
        nullable=False,
        default=utcnow,
        onupdate=utcnow,
        server_default=func.now(),
    )
