"""Shared test fixtures.

The suite runs entirely offline against SQLite and mocked HTTP, so it needs no
Postgres, no Redis and no network. Environment variables are set before any
application module is imported, because ``Settings`` is read at import time.
"""

from __future__ import annotations

import os
from collections.abc import Iterator

os.environ.update(
    ENVIRONMENT="development",
    DATABASE_URL_OVERRIDE="sqlite+pysqlite:///:memory:",
    REDIS_URL="memory://",
    CELERY_BROKER_URL="memory://",
    CELERY_RESULT_BACKEND="cache+memory://",
    # Lets the fetcher talk to test hosts without DNS resolution or IP pinning,
    # which is what respx needs to intercept requests by URL.
    ALLOW_PRIVATE_NETWORKS="true",
    RESPECT_ROBOTS_TXT="false",
    DEFAULT_DELAY_SECONDS="0",
    LOG_LEVEL="WARNING",
)

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.logging import JobLogCollector
from app.db.base import Base
from app.schemas.extraction import ExtractionConfig

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")


@pytest.fixture(scope="session")
def engine():
    """One in-memory SQLite database shared by every connection in a test."""
    # Importing the app's session module installs its "connect" listener, which
    # turns on SQLite foreign-key enforcement. Without it, ON DELETE CASCADE
    # would silently do nothing here while working fine on Postgres.
    import app.db.session
    import app.models  # noqa: F401  registers the mappers

    test_engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    Base.metadata.create_all(test_engine)
    yield test_engine
    test_engine.dispose()


@pytest.fixture
def db(engine) -> Iterator[Session]:
    """A session rolled back after each test so tests stay independent."""
    connection = engine.connect()
    transaction = connection.begin()
    session = sessionmaker(bind=connection, expire_on_commit=False)()
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()


@pytest.fixture
def client(db, monkeypatch) -> Iterator[TestClient]:
    """A TestClient whose requests use the rolled-back test session.

    Rate limiting is off by default: the limiter is process-global, so leaving
    it on would make results depend on how many tests ran before this one.
    ``test_api.py`` re-enables it for the one test that asserts on it.
    """
    from app.api.deps import db_session, limiter
    from app.main import create_app

    monkeypatch.setattr(limiter, "enabled", False)

    app = create_app()
    app.dependency_overrides[db_session] = lambda: db

    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client

    app.dependency_overrides.clear()


@pytest.fixture
def queued_tasks(monkeypatch) -> list[str]:
    """Capture Celery dispatches instead of needing a broker and a worker."""
    from app.api.routes import scrape as scrape_route

    dispatched: list[str] = []
    monkeypatch.setattr(
        scrape_route.run_scrape_job, "delay", lambda job_id: dispatched.append(job_id)
    )
    return dispatched


# --------------------------------------------------------------------------- #
# HTML fixtures
# --------------------------------------------------------------------------- #


def load_fixture(name: str) -> str:
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as handle:
        return handle.read()


@pytest.fixture
def products_html() -> str:
    return load_fixture("products.html")


@pytest.fixture
def products_page2_html() -> str:
    return load_fixture("products_page2.html")


@pytest.fixture
def messy_html() -> str:
    return load_fixture("messy.html")


@pytest.fixture
def product_config() -> ExtractionConfig:
    """The configuration from design document section 5, with types added."""
    return ExtractionConfig.model_validate(
        {
            "name": "Product Scraper",
            "item_selector": ".product",
            "fields": [
                {"name": "product_name", "selector": ".product-title", "type": "text"},
                {"name": "price", "selector": ".price", "type": "price"},
                {"name": "rating", "selector": ".rating", "type": "rating"},
                {"name": "availability", "selector": ".availability", "type": "boolean"},
            ],
            "render": "static",
            "delay_seconds": 0,
        }
    )


@pytest.fixture
def job_logger() -> JobLogCollector:
    return JobLogCollector("test-job")
