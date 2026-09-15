"""API key authentication and per-key isolation.

The rest of the suite runs with authentication disabled, which is the local
development default. These tests build their own app with keys configured, so
both modes are covered.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from app.core.auth import ANONYMOUS, authenticate, parse_api_keys
from app.core.config import Settings
from app.core.errors import AuthenticationError
from app.models.job import JobStatus, ScrapingJob

ALICE = "alice-secret-key"
BOB = "bob-secret-key"


@pytest.fixture
def auth_client(db, monkeypatch) -> TestClient:
    """A client whose app has two API keys configured."""
    from app.api.deps import db_session, limiter
    from app.core import auth as auth_module
    from app.core import config as config_module

    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setattr(
        config_module.settings,
        "api_key_map",
        {ALICE: "alice", BOB: "bob"},
        raising=False,
    )
    monkeypatch.setattr(auth_module, "settings", config_module.settings)

    from app.main import create_app

    app = create_app()
    app.dependency_overrides[db_session] = lambda: db
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client
    app.dependency_overrides.clear()


def headers(key: str) -> dict[str, str]:
    return {"X-API-Key": key}


def make_job(db, *, user_id: str, target_url: str = "https://example.com/") -> ScrapingJob:
    job = ScrapingJob(
        target_url=target_url,
        status=JobStatus.COMPLETED,
        configuration={"name": "c", "item_selector": ".p", "fields": []},
        user_id=user_id,
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    return job


# --------------------------------------------------------------------------- #
# Key parsing
# --------------------------------------------------------------------------- #


def test_label_and_secret_are_split_on_the_first_colon():
    assert parse_api_keys(["alice:s3cret"]) == {"s3cret": "alice"}


def test_a_secret_may_itself_contain_a_colon():
    assert parse_api_keys(["alice:a:b:c"]) == {"a:b:c": "alice"}


def test_a_bare_key_gets_a_derived_non_secret_label():
    mapping = parse_api_keys(["abcdefghijklmnop"])
    assert mapping == {"abcdefghijklmnop": "key-abcdefgh"}


def test_blank_and_valueless_entries_are_ignored():
    assert parse_api_keys(["", "   ", "label:"]) == {}


def test_multiple_keys_are_all_registered():
    assert parse_api_keys(["a:1", "b:2"]) == {"1": "a", "2": "b"}


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #


def test_api_keys_accept_a_comma_separated_string():
    assert Settings(api_keys="a:1,b:2").api_key_map == {"1": "a", "2": "b"}


def test_api_keys_accept_a_json_array():
    assert Settings(api_keys='["a:1"]').api_key_map == {"1": "a"}


def test_auth_is_disabled_when_no_keys_are_configured():
    assert Settings(api_keys=[]).auth_enabled is False


def test_production_without_keys_refuses_to_start():
    with pytest.raises(RuntimeError, match="API_KEYS"):
        Settings(environment="production", api_keys=[]).assert_auth_configured()


def test_production_with_keys_starts():
    Settings(environment="production", api_keys=["a:1"]).assert_auth_configured()


def test_development_without_keys_is_allowed():
    Settings(environment="development", api_keys=[]).assert_auth_configured()


# --------------------------------------------------------------------------- #
# authenticate()
# --------------------------------------------------------------------------- #


def test_authenticate_returns_anonymous_when_auth_is_off(monkeypatch):
    from app.core import config as config_module

    monkeypatch.setattr(config_module.settings, "api_key_map", {}, raising=False)
    assert authenticate(None) is ANONYMOUS


def test_authenticate_rejects_a_missing_key(monkeypatch):
    from app.core import config as config_module

    monkeypatch.setattr(config_module.settings, "api_key_map", {ALICE: "alice"}, raising=False)
    with pytest.raises(AuthenticationError):
        authenticate(None)


def test_authenticate_rejects_an_unknown_key(monkeypatch):
    from app.core import config as config_module

    monkeypatch.setattr(config_module.settings, "api_key_map", {ALICE: "alice"}, raising=False)
    with pytest.raises(AuthenticationError):
        authenticate("not-a-real-key")


def test_authenticate_resolves_a_known_key_to_its_label(monkeypatch):
    from app.core import config as config_module

    monkeypatch.setattr(config_module.settings, "api_key_map", {ALICE: "alice"}, raising=False)
    assert authenticate(ALICE).id == "alice"


# --------------------------------------------------------------------------- #
# The HTTP surface
# --------------------------------------------------------------------------- #


def test_health_stays_public(auth_client):
    """A load balancer cannot present a key."""
    assert auth_client.get("/health").status_code == 200


def test_an_endpoint_without_a_key_is_401(auth_client):
    response = auth_client.get("/api/v1/jobs")
    assert response.status_code == 401
    assert response.json()["code"] == "unauthorized"


def test_an_endpoint_with_a_bad_key_is_401(auth_client):
    response = auth_client.get("/api/v1/jobs", headers=headers("wrong"))
    assert response.status_code == 401


def test_an_endpoint_with_a_good_key_succeeds(auth_client):
    assert auth_client.get("/api/v1/jobs", headers=headers(ALICE)).status_code == 200


def test_the_401_body_does_not_say_whether_the_key_was_missing_or_wrong(auth_client):
    """Telling the two apart only helps someone guessing keys."""
    missing = auth_client.get("/api/v1/jobs").json()
    wrong = auth_client.get("/api/v1/jobs", headers=headers("wrong")).json()
    assert missing == wrong


def test_the_401_body_leaks_no_internals(auth_client):
    body = auth_client.get("/api/v1/jobs", headers=headers("wrong")).json()
    assert set(body) == {"code", "message"}
    serialised = str(body).lower()
    for secret in (ALICE, BOB, "traceback", "sqlalchemy"):
        assert secret.lower() not in serialised


@pytest.mark.parametrize(
    "method,path",
    [
        ("get", "/api/v1/jobs"),
        ("get", "/api/v1/limits"),
        ("get", "/api/v1/configs"),
        ("get", "/api/v1/configs/templates"),
        ("post", "/api/v1/scrape"),
        ("post", "/api/v1/tools/autodetect"),
        ("post", "/api/v1/tools/preview"),
        ("post", "/api/v1/tools/robots-check"),
    ],
)
def test_every_v1_endpoint_requires_a_key(auth_client, method, path):
    """The guard is applied to the router, so this covers new routes too."""
    response = auth_client.request(method, path, json={})
    assert response.status_code == 401, f"{method.upper()} {path} was reachable"


# --------------------------------------------------------------------------- #
# Per-key isolation
# --------------------------------------------------------------------------- #


def test_history_shows_only_your_own_jobs(auth_client, db):
    mine = make_job(db, user_id="alice")
    theirs = make_job(db, user_id="bob", target_url="https://other.example/")

    payload = auth_client.get("/api/v1/jobs", headers=headers(ALICE)).json()
    ids = [job["id"] for job in payload["jobs"]]

    assert str(mine.id) in ids
    assert str(theirs.id) not in ids


def test_reading_another_keys_job_is_404_not_403(auth_client, db):
    """403 would confirm the ID exists."""
    theirs = make_job(db, user_id="bob")
    response = auth_client.get(f"/api/v1/scrape/{theirs.id}", headers=headers(ALICE))
    assert response.status_code == 404
    assert response.json()["code"] == "job_not_found"


def test_a_missing_job_and_another_keys_job_are_indistinguishable(auth_client, db):
    theirs = make_job(db, user_id="bob")
    absent = uuid.uuid4()

    a = auth_client.get(f"/api/v1/scrape/{theirs.id}", headers=headers(ALICE))
    b = auth_client.get(f"/api/v1/scrape/{absent}", headers=headers(ALICE))
    assert a.status_code == b.status_code == 404
    assert a.json() == b.json()


def test_results_of_another_keys_job_are_not_readable(auth_client, db):
    theirs = make_job(db, user_id="bob")
    response = auth_client.get(
        f"/api/v1/scrape/{theirs.id}/results", headers=headers(ALICE)
    )
    assert response.status_code == 404


def test_exporting_another_keys_job_is_refused(auth_client, db):
    theirs = make_job(db, user_id="bob")
    response = auth_client.get(
        f"/api/v1/scrape/{theirs.id}/export?format=csv", headers=headers(ALICE)
    )
    assert response.status_code == 404


def test_cancelling_another_keys_job_is_refused(auth_client, db):
    theirs = make_job(db, user_id="bob")
    response = auth_client.post(
        f"/api/v1/scrape/{theirs.id}/cancel", headers=headers(ALICE)
    )
    assert response.status_code == 404


def test_deleting_another_keys_job_is_refused_and_leaves_it_intact(auth_client, db):
    theirs = make_job(db, user_id="bob")
    response = auth_client.delete(f"/api/v1/scrape/{theirs.id}", headers=headers(ALICE))

    assert response.status_code == 404
    assert db.get(ScrapingJob, theirs.id) is not None


def test_each_key_sees_its_own_job(auth_client, db):
    alice_job = make_job(db, user_id="alice")
    bob_job = make_job(db, user_id="bob", target_url="https://other.example/")

    assert (
        auth_client.get(f"/api/v1/scrape/{alice_job.id}", headers=headers(ALICE)).status_code
        == 200
    )
    assert (
        auth_client.get(f"/api/v1/scrape/{bob_job.id}", headers=headers(BOB)).status_code
        == 200
    )


def test_a_queued_job_records_the_calling_key_as_its_owner(auth_client, db, queued_tasks):
    response = auth_client.post(
        "/api/v1/scrape",
        headers=headers(BOB),
        json={
            "target_url": "https://example.com/",
            "config": {
                "name": "Owned",
                "item_selector": ".p",
                "fields": [{"name": "t", "selector": "h1", "type": "text"}],
            },
        },
    )
    assert response.status_code == 202
    job = db.get(ScrapingJob, uuid.UUID(response.json()["job_id"]))
    assert job.user_id == "bob"


# --------------------------------------------------------------------------- #
# Documentation
# --------------------------------------------------------------------------- #


def test_openapi_advertises_the_api_key_scheme(auth_client):
    schema = auth_client.get("/openapi.json").json()
    assert schema["components"]["securitySchemes"]["ApiKeyAuth"]["name"] == "X-API-Key"


def test_openapi_marks_health_as_public(auth_client):
    schema = auth_client.get("/openapi.json").json()
    assert "security" not in schema["paths"]["/health"]["get"]


def test_openapi_marks_a_guarded_route_as_requiring_the_key(auth_client):
    schema = auth_client.get("/openapi.json").json()
    assert schema["paths"]["/api/v1/jobs"]["get"]["security"] == [{"ApiKeyAuth": []}]
