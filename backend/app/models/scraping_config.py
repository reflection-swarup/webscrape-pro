"""The ``scraping_configs`` table: reusable, named extraction configurations.

Saving a configuration is what turns the project into a platform rather than a
one-site scraper (design document section 2): a client configures the fields for
a site once, then re-runs it on demand.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Boolean, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, JSONType, TimestampMixin, UUIDPrimaryKeyMixin


class ScrapingConfig(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "scraping_configs"

    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    target_url: Mapped[str | None] = mapped_column(Text, nullable=True)

    # The serialised ExtractionConfig schema (item selector, fields, pagination).
    configuration: Mapped[dict[str, Any]] = mapped_column(
        JSONType, nullable=False, default=dict
    )

    user_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)

    # Built-in presets shipped with the product (e-commerce, jobs, news, ...).
    # They are read-only: editing one clones it into a user-owned config.
    is_template: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # Bumped on every edit so a job can record which revision it ran against.
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    __table_args__ = (
        UniqueConstraint("user_id", "name", name="uq_scraping_configs_user_name"),
    )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<ScrapingConfig {self.id} {self.name!r} v{self.version}>"
