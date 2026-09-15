"""``GET /scrape/{job_id}/export`` -- CSV, Excel and JSON downloads."""

from __future__ import annotations

import re
import uuid

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.orm import Session

from app.api.deps import client_id, db_session
from app.core.errors import WebScrapeError
from app.models.job import JobStatus
from app.schemas.common import ErrorResponse, ExportFormat
from app.services import job_service
from app.services.exporter import export_records

router = APIRouter(tags=["exports"])


class JobNotExportableError(WebScrapeError):
    status_code = 409
    code = "job_not_exportable"
    message = "This job has no results to export yet."


def _export_name(target_url: str) -> str:
    """A filename derived from the site being scraped."""
    host = re.sub(r"^www\.", "", target_url.split("//")[-1].split("/")[0])
    slug = re.sub(r"[^A-Za-z0-9]+", "-", host).strip("-")
    return slug or "webscrape-export"


@router.get(
    "/scrape/{job_id}/export",
    summary="Download results as CSV, Excel or JSON",
    response_class=Response,
    responses={
        200: {
            "content": {
                "text/csv": {},
                "application/json": {},
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": {},
            },
            "description": "The export file",
        },
        404: {"model": ErrorResponse, "description": "Job not found"},
        409: {"model": ErrorResponse, "description": "Job has no results yet"},
    },
)
def export_job_results(
    request: Request,
    job_id: uuid.UUID,
    export_format: ExportFormat = Query(
        default=ExportFormat.CSV,
        alias="format",
        description="csv, xlsx or json",
    ),
    include_invalid: bool = Query(
        default=False,
        description="Include records that failed validation",
    ),
    db: Session = Depends(db_session),
) -> Response:
    """Generate and download the dataset for a job.

    Only records that passed validation are exported by default: an export is
    the deliverable a client pays for, so bad rows should not be in it unless
    they are asked for explicitly.
    """
    job = job_service.get_job(db, job_id, owner=client_id(request))

    if job.status is JobStatus.QUEUED:
        raise JobNotExportableError(
            "This job has not started yet. Wait for it to finish before exporting."
        )

    records = job_service.all_record_data(db, job_id, valid_only=not include_invalid)

    if not records:
        raise JobNotExportableError(
            "This job produced no records, so there is nothing to export."
        )

    columns = [
        field["name"]
        for field in (job.configuration or {}).get("fields", [])
        if isinstance(field, dict) and "name" in field
    ]

    result = export_records(
        records,
        export_format,
        columns=columns,
        name=_export_name(job.target_url),
        metadata={
            "job_id": str(job.id),
            "target_url": job.target_url,
            "status": job.status.value,
            "records_found": job.records_found,
            "records_valid": job.records_valid,
            "records_duplicate": job.records_duplicate,
            "completed_at": job.completed_at.isoformat() if job.completed_at else None,
            "quality_score": (job.quality_report or {}).get("score"),
        },
    )

    return Response(
        content=result.content,
        media_type=result.media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{result.filename}"',
            "Content-Length": str(len(result.content)),
            # The dataset changes as jobs re-run; never let a proxy serve a stale file.
            "Cache-Control": "no-store",
        },
    )
