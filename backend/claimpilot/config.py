"""Application settings, loaded only from environment variables (and .env locally)."""

from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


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
    checkpoint_backend: Literal["memory", "postgres"] = "memory"
    """Where paused claims (waiting for a reviewer) are saved."""
    usd_to_inr: Decimal = Decimal("88.0")

    # Storage
    document_store_dir: str = "data/uploads"

    @field_validator("anthropic_api_key", "groq_api_key", mode="before")
    @classmethod
    def _blank_key_is_none(cls, v: object) -> object:
        """`KEY=` in .env means "not set", not an empty key."""
        return None if v in ("", None) else v


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
