"""Application settings, loaded from environment variables / .env."""

from __future__ import annotations

from functools import cached_property, lru_cache
from typing import Annotated, Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ---------- Application ----------
    app_name: str = "WebScrape Pro"
    environment: Literal["development", "staging", "production"] = "development"
    log_level: str = "INFO"
    secret_key: str = "change-me"

    # ---------- API ----------
    api_v1_prefix: str = "/api/v1"
    # NoDecode is required: without it pydantic-settings tries to JSON-decode
    # any complex-typed field coming from the environment, and a plain
    # comma-separated CORS_ORIGINS raises before the validator below can run.
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:5173"]
    )

    # ---------- Database ----------
    postgres_user: str = "webscrape"
    postgres_password: str = "webscrape"
    postgres_db: str = "webscrape"
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    database_url_override: str | None = None

    # ---------- Redis / Celery ----------
    redis_url: str = "redis://localhost:6379/0"
    celery_broker_url: str = "redis://localhost:6379/1"
    celery_result_backend: str = "redis://localhost:6379/2"

    # ---------- Scraping limits ----------
    max_pages_per_job: int = 50
    max_records_per_job: int = 5_000
    max_job_duration_seconds: int = 900
    max_response_bytes: int = 5 * 1024 * 1024
    request_timeout_seconds: float = 20.0
    max_redirects: int = 5
    default_delay_seconds: float = 1.0
    max_concurrent_requests_per_domain: int = 2

    # ---------- Safety ----------
    respect_robots_txt: bool = True
    allow_private_networks: bool = False
    user_agent: str = "WebScrapePro/1.0 (+https://github.com/reflection-swarup/webscrape-pro)"

    # ---------- Authentication ----------
    # ``label:secret`` pairs, comma-separated. Empty means the API is open,
    # which is refused in production by assert_auth_configured() below.
    api_keys: Annotated[list[str], NoDecode] = Field(default_factory=list)

    # ---------- Rate limiting ----------
    rate_limit_scrape_per_minute: int = 10

    # ---------- Storage ----------
    export_dir: str = "./storage/exports"

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        """Accept either a comma-separated string or a JSON array."""
        if isinstance(value, str):
            text = value.strip()
            if text.startswith("["):
                import json

                return json.loads(text)
            return [origin.strip() for origin in text.split(",") if origin.strip()]
        return value

    @field_validator("api_keys", mode="before")
    @classmethod
    def _split_api_keys(cls, value: object) -> object:
        """Accept either a comma-separated string or a JSON array."""
        if isinstance(value, str):
            text = value.strip()
            if text.startswith("["):
                import json

                return json.loads(text)
            return [entry.strip() for entry in text.split(",") if entry.strip()]
        return value

    @cached_property
    def api_key_map(self) -> dict[str, str]:
        """``{secret: label}`` for every configured key. Empty means auth is off."""
        from app.core.auth import parse_api_keys

        return parse_api_keys(self.api_keys)

    @property
    def auth_enabled(self) -> bool:
        return bool(self.api_key_map)

    def assert_auth_configured(self) -> None:
        """Refuse to serve an unauthenticated API in production.

        The scraper fetches arbitrary URLs on the caller's behalf. Left open on
        a public deployment it is an anonymous proxy that will get the host
        blocklisted, so this is a hard failure at startup rather than a warning
        nobody reads.
        """
        if self.is_production and not self.auth_enabled:
            raise RuntimeError(
                "ENVIRONMENT=production requires API_KEYS to be set. "
                "Refusing to start an unauthenticated public scraper."
            )

    @property
    def database_url(self) -> str:
        if self.database_url_override:
            return self.database_url_override
        return (
            f"postgresql+psycopg://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @property
    def is_production(self) -> bool:
        return self.environment == "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
