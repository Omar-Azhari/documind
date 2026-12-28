"""Application configuration.

Every setting comes from the environment (or a `.env` file). Defaults are chosen so that a
fresh checkout runs as a local demo: no API keys, rule-based extraction and search on this
machine. Document content never leaves the server.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]
DEV_SECRET = "dev-only-insecure-secret-change-me"  # noqa: S105 - rejected outside development


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(str(REPO_ROOT / ".env"),),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: Literal["development", "test", "production"] = "development"
    demo_mode: bool = True
    log_level: str = "INFO"
    log_json: bool = True

    database_url: str = "postgresql+psycopg://postgres@127.0.0.1:54329/documind"
    redis_url: str | None = "redis://127.0.0.1:63790/0"

    # Object storage
    storage_backend: Literal["filesystem", "s3"] = "filesystem"
    storage_dir: Path = REPO_ROOT / ".devstack" / "storage"
    s3_endpoint_url: str | None = None
    s3_bucket: str = "documind"
    s3_access_key: str | None = None
    s3_secret_key: str | None = None
    s3_region: str = "us-east-1"

    # Security
    secret_key: str = DEV_SECRET
    session_ttl_hours: int = 12
    cookie_secure: bool = False
    # Comma-separated in the environment (NoDecode: not parsed as JSON), e.g. ALLOWED_ORIGINS=https://a,https://b
    allowed_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:3100", "http://127.0.0.1:3100"]
    )
    # Where the API is reachable from the worker (used for the local accounting-sandbox webhook URL).
    api_base_url: str = "http://127.0.0.1:8010"
    signed_url_ttl_seconds: int = 300

    # Upload and parsing limits
    upload_max_bytes: int = 20 * 1024 * 1024
    upload_max_files: int = 10
    pdf_max_pages: int = 50
    text_max_chars: int = 400_000
    parse_timeout_seconds: int = 60
    parse_memory_mb: int = 1024
    render_scale: float = 1.5

    # Rate limits (requests per window)
    rate_login_per_minute: int = 10
    rate_upload_per_minute: int = 30
    rate_search_per_minute: int = 120
    rate_ask_per_minute: int = 30

    # Pipeline / worker
    job_max_attempts: int = 3
    job_lease_seconds: int = 90
    worker_heartbeat_seconds: int = 5
    job_backoff_base_seconds: int = 5
    worker_poll_seconds: float = 2.0
    worker_id: str | None = None

    # Providers
    ocr_provider: Literal["auto", "tesseract", "none"] = "auto"
    tesseract_cmd: str | None = None
    embeddings_provider: Literal["hashing", "none"] = "hashing"
    embeddings_dim: int = 256

    # Retention and integrations
    retention_default_days: int = 365
    webhook_allowed_hosts: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["127.0.0.1", "localhost"])

    @field_validator("allowed_origins", "webhook_allowed_hosts", mode="before")
    @classmethod
    def _split_csv(cls, v: object) -> object:
        if isinstance(v, str):
            return [item.strip() for item in v.split(",") if item.strip()]
        return v

    @model_validator(mode="after")
    def _production_guards(self) -> Settings:
        if self.app_env == "production":
            if self.secret_key == DEV_SECRET or len(self.secret_key) < 32:
                raise ValueError("SECRET_KEY must be set to a random value of at least 32 characters")
            if not self.cookie_secure:
                raise ValueError("COOKIE_SECURE must be true in production")
        return self

    @property
    def embeddings_label(self) -> str:
        if self.embeddings_provider == "hashing":
            return f"Hashed n-gram vectors ({self.embeddings_dim}-d)"
        return "Disabled"


@lru_cache
def get_settings() -> Settings:
    return Settings()
