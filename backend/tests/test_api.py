"""API contract tests.

These check the endpoints from design document section 9, plus the promise from
section 11 that no error response ever carries internal detail.
"""

from __future__ import annotations

import socket
import uuid

import pytest

from app.core import security
from app.models.job import JobStatus, ScrapingJob
from app.models.record import ScrapedRecord

VALID_CONFIG = {
    "name": "Product Scraper",
    "item_selector": ".product",
    "fields": [
        {"name": "product_name", "selector": ".product-title"},
        {"name": "price", "selector": ".price", "type": "price"},
    ],
}

PUBLIC_URL = "https://books.toscrape.com/"


@pytest.fixture(autouse=True)
def _enforce_ssrf_checks(monkeypatch):
    """Exercise the API with production SSRF behaviour, but without real DNS.

    The suite-wide ``ALLOW_PRIVATE_NETWORKS`` escape hatch exists so respx can
    intercept requests in the pipeline tests; here it would hide the very
    rejections these tests assert on. Name resolution is stubbed to a public
    address so the checks run offline -- literal private IPs never reach the
    resolver, so they are still caught.
    """
    monkeypatch.setattr(security.settings, "allow_private_networks", False)
    monkeypatch.setattr(
        security, "_resolve", lambda host, port: [(socket.AF_INET, "93.184.216.34")]
    )


@pytest.fixture
def scrape_body():
    return {"target_url": PUBLIC_URL, "config": VALID_CONFIG, "max_pages": 1}


# --------------------------------------------------------------------------- #
# Job creation
# --------------------------------------------------------------------------- #


def test_create_job_returns_202_with_an_id(client, scrape_body, queued_tasks):
    response = client.post("/api/v1/scrape", json=scrape_body)

    assert response.status_code == 202
    payload = response.json()
    assert payload["status"] == JobStatus.QUEUED.value
    assert uuid.UUID(payload["job_id"])
    assert payload["status_url"].endswith(payload["job_id"])
    # The request must not have waited for the scrape itself.
    assert queued_tasks == [payload["job_id"]]


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "http://169.254.169.254/",
        "ftp://example.com/",
        "http://localhost:6379/",
    ],
)
def test_blocked_urls_are_rejected_before_a_job_is_created(
    client, url, queued_tasks, db
):
    response = client.post(
        "/api/v1/scrape", json={"target_url": url, "config": VALID_CONFIG}
    )

    assert response.status_code == 400
    assert response.json()["code"] in {"blocked_url", "invalid_url"}
    assert queued_tasks == []
    assert db.query(ScrapingJob).count() == 0


def test_error_responses_never_leak_internals(client):
    response = client.post(
        "/api/v1/scrape", json={"target_url": "http://10.0.0.1/", "config": VALID_CONFIG}
    )
    body = response.text

    assert set(response.json()) == {"code", "message"}
    for leak in ("Traceback", "File \"", "app/core", "sqlalchemy", "detail"):
        assert leak not in body


def test_invalid_selector_is_a_422_with_field_problems(client):
    response = client.post(
        "/api/v1/scrape",
        json={
            "target_url": PUBLIC_URL,
            "config": {
                "name": "bad",
                "fields": [{"name": "x", "selector": ">>>not css("}],
            },
        },
    )

    assert response.status_code == 422
    payload = response.json()
    assert payload["code"] == "validation_error"
    assert payload["problems"]


def test_config_and_config_id_are_mutually_exclusive(client):
    response = client.post(
        "/api/v1/scrape",
        json={
            "target_url": PUBLIC_URL,
            "config": VALID_CONFIG,
            "config_id": str(uuid.uuid4()),
        },
    )
    assert response.status_code == 422


def test_max_pages_beyond_the_limit_is_rejected(client):
    response = client.post(
        "/api/v1/scrape",
        json={"target_url": PUBLIC_URL, "config": VALID_CONFIG, "max_pages": 100_000},
    )
    assert response.status_code == 422


# --------------------------------------------------------------------------- #
# Status, results, history
# --------------------------------------------------------------------------- #


def make_job(db, **overrides) -> ScrapingJob:
    defaults = {"target_url": PUBLIC_URL, "status": JobStatus.COMPLETED}
    defaults.update(overrides)
    job = ScrapingJob(
        configuration=VALID_CONFIG,
        pages_requested=1,
        pages_fetched=1,
        records_found=2,
        records_valid=2,
        logs=[{"timestamp": "2026-01-01T00:00:00+00:00", "level": "info", "message": "Job started"}],
        quality_report={"score": 95, "grade": "excellent"},
        **defaults,
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    return job


def add_records(db, job, count=2, valid=True):
    for index in range(count):
        db.add(
            ScrapedRecord(
                job_id=job.id,
                data={"product_name": f"Item {index}", "price": 10.0 + index},
                source_url=PUBLIC_URL,
                page_number=1,
                position=index,
                is_valid=valid,
            )
        )
    db.commit()


def test_get_job_status(client, db):
    job = make_job(db)
    response = client.get(f"/api/v1/scrape/{job.id}")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "COMPLETED"
    assert payload["progress_percent"] == 100
    assert payload["logs"][0]["message"] == "Job started"
    assert payload["quality_report"]["score"] == 95


def test_get_job_status_404_for_unknown_id(client):
    response = client.get(f"/api/v1/scrape/{uuid.uuid4()}")
    assert response.status_code == 404
    assert response.json()["code"] == "job_not_found"


def test_get_results_is_paged_and_ordered(client, db):
    job = make_job(db)
    add_records(db, job, count=5)

    response = client.get(f"/api/v1/scrape/{job.id}/results?limit=2&offset=0")
    payload = response.json()

    assert response.status_code == 200
    assert payload["total"] == 5
    assert len(payload["records"]) == 2
    assert payload["columns"] == ["product_name", "price"]
    assert payload["records"][0]["data"]["product_name"] == "Item 0"


def test_results_can_exclude_invalid_records(client, db):
    job = make_job(db)
    add_records(db, job, count=2, valid=True)
    add_records(db, job, count=3, valid=False)

    assert client.get(f"/api/v1/scrape/{job.id}/results").json()["total"] == 5
    assert (
        client.get(f"/api/v1/scrape/{job.id}/results?valid_only=true").json()["total"] == 2
    )


def test_job_history_is_newest_first(client, db):
    older = make_job(db)
    newer = make_job(db, target_url="https://quotes.toscrape.com/")

    payload = client.get("/api/v1/jobs").json()
    ids = [job["id"] for job in payload["jobs"]]

    assert payload["total"] == 2
    assert ids.index(str(newer.id)) < ids.index(str(older.id))


def test_job_history_filters_by_status(client, db):
    make_job(db)
    make_job(db, status=JobStatus.FAILED, target_url="https://x.example/")

    payload = client.get("/api/v1/jobs?status=FAILED").json()
    assert payload["total"] == 1
    assert payload["jobs"][0]["status"] == "FAILED"


def test_cancel_and_delete(client, db):
    job = make_job(db, status=JobStatus.RUNNING)

    cancelled = client.post(f"/api/v1/scrape/{job.id}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "CANCELLED"

    assert client.delete(f"/api/v1/scrape/{job.id}").status_code == 204
    assert client.get(f"/api/v1/scrape/{job.id}").status_code == 404


def test_deleting_a_job_removes_its_records(client, db):
    job = make_job(db)
    add_records(db, job, count=3)
    job_id = job.id

    client.delete(f"/api/v1/scrape/{job_id}")
    assert db.query(ScrapedRecord).filter_by(job_id=job_id).count() == 0


# --------------------------------------------------------------------------- #
# Exports
# --------------------------------------------------------------------------- #


def test_csv_export(client, db):
    job = make_job(db)
    add_records(db, job, count=3)

    response = client.get(f"/api/v1/scrape/{job.id}/export?format=csv")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]
    body = response.content.decode("utf-8-sig")
    assert body.splitlines()[0] == "product_name,price"
    assert "Item 0" in body


def test_xlsx_export_is_a_real_workbook(client, db):
    import io

    from openpyxl import load_workbook

    job = make_job(db)
    add_records(db, job, count=2)

    response = client.get(f"/api/v1/scrape/{job.id}/export?format=xlsx")
    assert response.status_code == 200

    workbook = load_workbook(io.BytesIO(response.content))
    rows = list(workbook.active.values)
    assert rows[0] == ("product_name", "price")
    assert rows[1][0] == "Item 0"


def test_json_export_includes_job_metadata(client, db):
    job = make_job(db)
    add_records(db, job, count=2)

    payload = client.get(f"/api/v1/scrape/{job.id}/export?format=json").json()

    assert payload["record_count"] == 2
    assert payload["job"]["job_id"] == str(job.id)
    assert payload["job"]["quality_score"] == 95
    assert payload["records"][0]["product_name"] == "Item 0"


def test_export_with_no_records_is_a_409(client, db):
    job = make_job(db)
    response = client.get(f"/api/v1/scrape/{job.id}/export?format=csv")

    assert response.status_code == 409
    assert response.json()["code"] == "job_not_exportable"


def test_export_of_a_queued_job_is_a_409(client, db):
    job = make_job(db, status=JobStatus.QUEUED)
    assert client.get(f"/api/v1/scrape/{job.id}/export").status_code == 409


def test_export_excludes_invalid_records_by_default(client, db):
    job = make_job(db)
    add_records(db, job, count=2, valid=True)
    add_records(db, job, count=4, valid=False)

    default = client.get(f"/api/v1/scrape/{job.id}/export?format=json").json()
    everything = client.get(
        f"/api/v1/scrape/{job.id}/export?format=json&include_invalid=true"
    ).json()

    assert default["record_count"] == 2
    assert everything["record_count"] == 6


# --------------------------------------------------------------------------- #
# Saved configurations and templates
# --------------------------------------------------------------------------- #


def test_template_library_is_listed(client):
    payload = client.get("/api/v1/configs/templates").json()

    assert payload["total"] >= 4
    keys = {template["key"] for template in payload["templates"]}
    assert {"books-demo", "quotes-demo"} <= keys
    verified = [t for t in payload["templates"] if t["verified"]]
    assert verified, "at least one template must be verified against a live demo site"


def test_every_template_is_a_valid_configuration(client):
    from app.schemas.extraction import ExtractionConfig

    for template in client.get("/api/v1/configs/templates").json()["templates"]:
        ExtractionConfig.model_validate(template["configuration"])


def test_saved_config_crud_round_trip(client):
    created = client.post(
        "/api/v1/configs",
        json={"name": "My shop", "configuration": VALID_CONFIG},
    )
    assert created.status_code == 201
    config_id = created.json()["id"]
    assert created.json()["version"] == 1

    updated = client.patch(
        f"/api/v1/configs/{config_id}",
        json={"configuration": {**VALID_CONFIG, "item_selector": ".card"}},
    )
    assert updated.status_code == 200
    assert updated.json()["version"] == 2
    assert updated.json()["configuration"]["item_selector"] == ".card"

    assert client.get("/api/v1/configs").json()["total"] == 1
    assert client.delete(f"/api/v1/configs/{config_id}").status_code == 204
    assert client.get(f"/api/v1/configs/{config_id}").status_code == 404


def test_duplicate_config_name_is_rejected(client):
    body = {"name": "Same name", "configuration": VALID_CONFIG}
    assert client.post("/api/v1/configs", json=body).status_code == 201

    clash = client.post("/api/v1/configs", json=body)
    assert clash.status_code == 400
    assert clash.json()["code"] == "invalid_configuration"


def test_creating_from_a_template_clones_it(client):
    response = client.post("/api/v1/configs/from-template/books-demo")

    assert response.status_code == 201
    assert response.json()["configuration"]["item_selector"] == "article.product_pod"

    # A second copy gets a distinct name rather than colliding.
    assert client.post("/api/v1/configs/from-template/books-demo").status_code == 201


def test_unknown_template_is_a_404(client):
    assert client.post("/api/v1/configs/from-template/nope").status_code == 404


def test_job_can_run_from_a_saved_config(client, queued_tasks, db):
    config_id = client.post(
        "/api/v1/configs", json={"name": "Saved", "configuration": VALID_CONFIG}
    ).json()["id"]

    response = client.post(
        "/api/v1/scrape", json={"target_url": PUBLIC_URL, "config_id": config_id}
    )

    assert response.status_code == 202
    job = db.get(ScrapingJob, uuid.UUID(response.json()["job_id"]))
    assert str(job.config_id) == config_id
    assert job.configuration["item_selector"] == ".product"


def test_job_with_an_unknown_config_id_is_a_404(client):
    response = client.post(
        "/api/v1/scrape",
        json={"target_url": PUBLIC_URL, "config_id": str(uuid.uuid4())},
    )
    assert response.status_code == 404


# --------------------------------------------------------------------------- #
# System
# --------------------------------------------------------------------------- #


def test_health_reports_dependency_state(client):
    payload = client.get("/health").json()
    assert payload["status"] in {"ok", "degraded"}
    assert payload["version"]


def test_openapi_documents_every_documented_endpoint(client):
    paths = client.get("/openapi.json").json()["paths"]
    for path in (
        "/api/v1/scrape",
        "/api/v1/scrape/{job_id}",
        "/api/v1/scrape/{job_id}/results",
        "/api/v1/scrape/{job_id}/export",
        "/api/v1/tools/autodetect",
        "/api/v1/tools/preview",
    ):
        assert path in paths


def test_rate_limit_returns_429(client, scrape_body, queued_tasks, monkeypatch):
    """The scrape endpoint is rate limited (design document section 12)."""
    from app.api.deps import limiter

    monkeypatch.setattr(limiter, "enabled", True)
    limiter.reset()

    statuses = [
        client.post("/api/v1/scrape", json=scrape_body).status_code for _ in range(15)
    ]

    assert 429 in statuses
    assert statuses[0] == 202
    body = client.post("/api/v1/scrape", json=scrape_body).json()
    assert body["code"] == "rate_limited"


def test_limits_endpoint_reports_server_caps(client):
    """The frontend sizes its inputs from this, so it must reflect settings."""
    from app.core.config import settings

    payload = client.get("/api/v1/limits").json()

    assert payload["max_pages_per_job"] == settings.max_pages_per_job
    assert payload["max_records_per_job"] == settings.max_records_per_job
    assert payload["max_job_duration_seconds"] == settings.max_job_duration_seconds
    assert payload["user_agent"] == settings.user_agent
