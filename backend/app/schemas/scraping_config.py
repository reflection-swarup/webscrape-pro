"""Saved-configuration CRUD schemas."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.extraction import ExtractionConfig


class ScrapingConfigCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=1000)
    target_url: str | None = None
    configuration: ExtractionConfig


class ScrapingConfigUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=1000)
    target_url: str | None = None
    configuration: ExtractionConfig | None = None


class ScrapingConfigOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    description: str | None = None
    target_url: str | None = None
    configuration: dict
    is_template: bool = False
    version: int = 1
    created_at: datetime
    updated_at: datetime


class ScrapingConfigListResponse(BaseModel):
    total: int
    configs: list[ScrapingConfigOut]
