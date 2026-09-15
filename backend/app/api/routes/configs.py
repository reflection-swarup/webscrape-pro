"""Saved configurations and the built-in template library."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import Pagination, client_id, db_session
from app.core.errors import ConfigurationError, ResourceNotFoundError
from app.models.scraping_config import ScrapingConfig
from app.schemas.common import ErrorResponse
from app.schemas.scraping_config import (
    ScrapingConfigCreate,
    ScrapingConfigListResponse,
    ScrapingConfigOut,
    ScrapingConfigUpdate,
)
from app.services.templates import get_template, list_templates

router = APIRouter(prefix="/configs", tags=["configurations"])

NOT_FOUND = {404: {"model": ErrorResponse, "description": "Configuration not found"}}


def _get_owned(db: Session, config_id: uuid.UUID, owner: str) -> ScrapingConfig:
    """Load a configuration that belongs to ``owner``.

    Someone else's configuration is reported as missing rather than forbidden,
    so the response cannot be used to probe which IDs exist. Built-in templates
    have no owner and stay readable by everyone.
    """
    config = db.get(ScrapingConfig, config_id)
    if config is None:
        raise ResourceNotFoundError(
            "The requested configuration does not exist.", detail=f"id={config_id}"
        )
    if config.user_id is not None and config.user_id != owner:
        raise ResourceNotFoundError(
            "The requested configuration does not exist.",
            detail=f"id={config_id} not owned by {owner}",
        )
    return config


@router.get("", response_model=ScrapingConfigListResponse, summary="List saved configurations")
def list_configs(
    request: Request,
    pagination: Pagination = Depends(),
    db: Session = Depends(db_session),
) -> ScrapingConfigListResponse:
    owner = client_id(request)
    # Unowned rows (built-in templates, pre-authentication data) stay visible,
    # matching _get_owned() above.
    mine = or_(ScrapingConfig.user_id == owner, ScrapingConfig.user_id.is_(None))
    total = db.execute(
        select(func.count()).select_from(ScrapingConfig).where(mine)
    ).scalar_one()
    configs = (
        db.execute(
            select(ScrapingConfig)
            .where(mine)
            .order_by(ScrapingConfig.updated_at.desc())
            .limit(pagination.limit)
            .offset(pagination.offset)
        )
        .scalars()
        .all()
    )
    return ScrapingConfigListResponse(
        total=total,
        configs=[ScrapingConfigOut.model_validate(config) for config in configs],
    )


@router.get("/templates", summary="List built-in configuration templates")
def get_templates() -> dict[str, object]:
    """Ready-made starting points.

    Entries flagged ``verified`` are tested against public demo sites and run as
    written; the rest are shapes to adapt to your own target site.
    """
    templates = list_templates()
    return {"total": len(templates), "templates": templates}


@router.post(
    "",
    response_model=ScrapingConfigOut,
    status_code=status.HTTP_201_CREATED,
    summary="Save a configuration",
)
def create_config(
    request: Request,
    payload: ScrapingConfigCreate,
    db: Session = Depends(db_session),
) -> ScrapingConfigOut:
    config = ScrapingConfig(
        name=payload.name,
        description=payload.description,
        target_url=payload.target_url,
        configuration=payload.configuration.model_dump(mode="json"),
        user_id=client_id(request),
    )
    db.add(config)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConfigurationError(
            f"You already have a configuration named {payload.name!r}.",
            detail=str(exc.orig),
        ) from exc

    db.refresh(config)
    return ScrapingConfigOut.model_validate(config)


@router.post(
    "/from-template/{template_key}",
    response_model=ScrapingConfigOut,
    status_code=status.HTTP_201_CREATED,
    summary="Save a copy of a built-in template",
    responses=NOT_FOUND,
)
def create_from_template(
    request: Request,
    template_key: str,
    db: Session = Depends(db_session),
) -> ScrapingConfigOut:
    """Clone a template into an editable saved configuration."""
    template = get_template(template_key)
    if template is None:
        raise ResourceNotFoundError(
            f"No template named {template_key!r}.", detail=f"template_key={template_key}"
        )

    user = client_id(request)
    name = str(template["name"])

    # Names are unique per user, so a second copy needs a distinct name.
    existing = db.execute(
        select(func.count())
        .select_from(ScrapingConfig)
        .where(ScrapingConfig.user_id == user, ScrapingConfig.name.like(f"{name}%"))
    ).scalar_one()
    if existing:
        name = f"{name} ({existing + 1})"

    config = ScrapingConfig(
        name=name,
        description=str(template["description"]),
        target_url=template.get("demo_url"),
        configuration=template["configuration"],
        user_id=user,
    )
    db.add(config)
    db.commit()
    db.refresh(config)
    return ScrapingConfigOut.model_validate(config)


@router.get(
    "/{config_id}",
    response_model=ScrapingConfigOut,
    summary="Get a saved configuration",
    responses=NOT_FOUND,
)
def get_config(
    request: Request, config_id: uuid.UUID, db: Session = Depends(db_session)
) -> ScrapingConfigOut:
    return ScrapingConfigOut.model_validate(
        _get_owned(db, config_id, client_id(request))
    )


@router.patch(
    "/{config_id}",
    response_model=ScrapingConfigOut,
    summary="Update a saved configuration",
    responses=NOT_FOUND,
)
def update_config(
    request: Request,
    config_id: uuid.UUID,
    payload: ScrapingConfigUpdate,
    db: Session = Depends(db_session),
) -> ScrapingConfigOut:
    config = _get_owned(db, config_id, client_id(request))

    if config.is_template:
        raise ConfigurationError(
            "Built-in templates cannot be edited. Save a copy first."
        )

    if payload.name is not None:
        config.name = payload.name
    if payload.description is not None:
        config.description = payload.description
    if payload.target_url is not None:
        config.target_url = payload.target_url
    if payload.configuration is not None:
        config.configuration = payload.configuration.model_dump(mode="json")
        # Jobs record the version they ran against, so an edit must bump it.
        config.version += 1

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConfigurationError(
            "A configuration with that name already exists.", detail=str(exc.orig)
        ) from exc

    db.refresh(config)
    return ScrapingConfigOut.model_validate(config)


@router.delete(
    "/{config_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    summary="Delete a saved configuration",
    responses=NOT_FOUND,
)
def delete_config(
    request: Request, config_id: uuid.UUID, db: Session = Depends(db_session)
) -> None:
    config = _get_owned(db, config_id, client_id(request))
    if config.is_template:
        raise ConfigurationError("Built-in templates cannot be deleted.")
    db.delete(config)
    db.commit()
