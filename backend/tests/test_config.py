"""Settings tests.

These exist because a settings bug does not fail a unit test -- it fails at
container start, which is the worst place to find one. ``CORS_ORIGINS`` in
particular is read from the environment as a plain comma-separated string, and
pydantic-settings will try to JSON-decode any complex-typed field unless told
not to.
"""

from __future__ import annotations

import pytest

from app.core.config import Settings


def test_cors_origins_accepts_a_comma_separated_string(monkeypatch):
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:5173,http://localhost:3000")
    settings = Settings(_env_file=None)

    assert settings.cors_origins == ["http://localhost:5173", "http://localhost:3000"]


def test_cors_origins_tolerates_spaces_and_trailing_commas(monkeypatch):
    monkeypatch.setenv("CORS_ORIGINS", " http://a.example , http://b.example ,")
    assert Settings(_env_file=None).cors_origins == [
        "http://a.example",
        "http://b.example",
    ]


def test_cors_origins_also_accepts_a_json_array(monkeypatch):
    monkeypatch.setenv("CORS_ORIGINS", '["http://a.example","http://b.example"]')
    assert Settings(_env_file=None).cors_origins == [
        "http://a.example",
        "http://b.example",
    ]


def test_cors_origins_has_a_usable_default(monkeypatch):
    monkeypatch.delenv("CORS_ORIGINS", raising=False)
    assert Settings(_env_file=None).cors_origins == ["http://localhost:5173"]


def test_database_url_is_built_from_the_parts(monkeypatch):
    for key, value in {
        "POSTGRES_USER": "u",
        "POSTGRES_PASSWORD": "p",
        "POSTGRES_HOST": "db",
        "POSTGRES_PORT": "5433",
        "POSTGRES_DB": "d",
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("DATABASE_URL_OVERRIDE", raising=False)

    assert Settings(_env_file=None).database_url == "postgresql+psycopg://u:p@db:5433/d"


def test_database_url_override_wins(monkeypatch):
    monkeypatch.setenv("DATABASE_URL_OVERRIDE", "sqlite+pysqlite:///:memory:")
    assert Settings(_env_file=None).database_url == "sqlite+pysqlite:///:memory:"


@pytest.mark.parametrize(
    ("environment", "expected"),
    [("production", True), ("development", False), ("staging", False)],
)
def test_is_production_flag(monkeypatch, environment, expected):
    monkeypatch.setenv("ENVIRONMENT", environment)
    assert Settings(_env_file=None).is_production is expected


def test_the_shipped_env_example_loads(monkeypatch):
    """Every key in .env.example must parse; that file is the setup instructions."""
    import pathlib

    example = pathlib.Path(__file__).resolve().parents[2] / ".env.example"
    if not example.exists():  # pragma: no cover - repository layout guard
        pytest.skip(".env.example not found")

    # conftest points the whole suite at SQLite; this test is about what a real
    # deployment reads from .env.example, so that override has to go.
    monkeypatch.delenv("DATABASE_URL_OVERRIDE", raising=False)

    for line in example.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        monkeypatch.setenv(key.strip(), value.strip())

    settings = Settings(_env_file=None)
    assert settings.cors_origins
    assert settings.max_pages_per_job > 0
    assert settings.database_url.startswith("postgresql+psycopg://")
