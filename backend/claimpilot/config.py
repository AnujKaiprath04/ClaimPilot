"""Application settings, loaded only from environment variables (and .env locally)."""

from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Environments that may run with the built-in development secrets. CI is one: it is
# a throwaway test run, and nothing it signs leaves the runner.
DEV_ENVS = ("local", "test", "ci")
DEV_JWT_SECRET = "dev-only-change-me-dev-only-change-me"  # noqa: S105 - refused outside dev
DEV_SEED_PASSWORD = "claimpilot-dev"  # noqa: S105 - documented local demo password


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: Literal["local", "test", "ci", "production"] = "local"
    log_level: str = "INFO"

    database_url: str = "postgresql+psycopg://claimpilot:claimpilot@localhost:5432/claimpilot"

    # LLM providers. Models are "provider:model" specs so a swap is config-only.
    anthropic_api_key: SecretStr | None = None
    groq_api_key: SecretStr | None = None
    reasoning_model: str = "anthropic:claude-opus-5-5"
    """Reasoning and vision steps (scanned documents, decisions)."""
    cheap_model: str = "groq:llama-3.3-70b-versatile"
    """Cheap text steps (extraction from a clean text layer, classification)."""

    # Extraction (Phase 2)
    ocr_min_confidence: float = Field(default=0.85, ge=0, le=1)
    """Below this mean OCR confidence a scan goes straight to the vision model."""
    extraction_max_retries: int = Field(default=2, ge=0, le=5)

    # Observability (used from Phase 2)
    langfuse_host: str = "http://localhost:3000"
    langfuse_public_key: str | None = None
    langfuse_secret_key: SecretStr | None = None
    tracing_enabled: bool = False
    """Send traces of claim runs and LLM calls to Langfuse (Phase 8)."""
    tracing_capture_content: bool = False
    """Also send the (PII-masked) prompts and outputs, not just metadata."""

    # Per-claim budgets, shared by every agent working on the claim
    max_llm_calls_per_claim: int = Field(default=12, ge=1)
    max_tokens_per_claim: int = Field(default=60_000, ge=1000)
    max_cost_inr_per_claim: Decimal = Field(default=Decimal("25"), gt=0)

    # Confidence router (Phase 5)
    auto_decision_min_confidence: float = Field(default=0.85, ge=0, le=1)
    """Below this the claim goes to a human, whatever the decision."""
    auto_approve_max_inr: Decimal = Field(default=Decimal("100000"), ge=0)
    """Payouts above this always get a human sign-off."""
    auto_reject_enabled: bool = False
    """If false (default) a person signs every rejection; if true, rule-only
    rejections (waiting periods, policy not in force) can be automatic."""
    checkpoint_backend: Literal["memory", "postgres"] = "postgres"
    """Where paused claims (waiting for a reviewer) are saved."""
    usd_to_inr: Decimal = Decimal("88.0")

    # Storage
    document_store_dir: str = "data/uploads"
    document_store_bucket: str | None = None
    """S3 bucket for uploads (AWS). When set, it is used instead of the folder."""
    document_store_prefix: str = "documents/"
    aws_region: str = "ap-south-1"

    # Claim processing (Phase 9)
    worker_mode: Literal["embedded", "external"] = "embedded"
    """embedded: the API process runs the workers (local). external: `make worker`
    processes run separately (AWS), so the API only takes uploads and answers."""
    job_max_attempts: int = Field(default=3, ge=1, le=10)
    job_lease_seconds: int = Field(default=900, ge=60)
    """A running job not finished within this time is assumed lost and taken again."""
    job_poll_seconds: float = Field(default=1.0, gt=0)

    # Rate limits (per client, per API process; the AWS WAF adds a global limit)
    login_rate_per_minute: int = Field(default=10, ge=1)
    upload_rate_per_hour: int = Field(default=30, ge=1)
    eval_reports_dir: str = "eval/reports"

    # API (Phase 6)
    jwt_secret: SecretStr = SecretStr(DEV_JWT_SECRET)
    """Signs login tokens. The development default is refused outside local/test."""
    jwt_expiry_minutes: int = Field(default=480, ge=5)
    cors_origins: str = "http://localhost:5173"
    """Comma-separated browser origins allowed to call the API (the Vite dev server)."""
    max_upload_mb: int = Field(default=10, ge=1, le=50)
    max_files_per_claim: int = Field(default=6, ge=3, le=20)
    review_sla_hours: int = Field(default=24, ge=1)
    """A claim sent to a person should be decided within this many hours."""
    seed_password: SecretStr = SecretStr(DEV_SEED_PASSWORD)
    """Password for the demo users created by `make seed` (refused outside local/test)."""
    worker_threads: int = Field(default=2, ge=1, le=16)
    """Claims processed at the same time by the API process."""

    @model_validator(mode="after")
    def _real_secret_outside_dev(self) -> Settings:
        if self.app_env not in DEV_ENVS and self.jwt_secret.get_secret_value() == DEV_JWT_SECRET:
            raise ValueError("set JWT_SECRET to a long random value outside local development")
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @field_validator("anthropic_api_key", "groq_api_key", mode="before")
    @classmethod
    def _blank_key_is_none(cls, v: object) -> object:
        """`KEY=` in .env, and the "unset" placeholder that Terraform puts in Secrets
        Manager before the real key is added, both mean "not set"."""
        return None if v in ("", "unset", None) else v


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
