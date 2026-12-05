"""Application settings, loaded only from environment variables (and .env locally)."""

from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: Literal["local", "test", "ci", "production"] = "local"
    log_level: str = "INFO"

    database_url: str = "postgresql+psycopg://claimpilot:claimpilot@localhost:5432/claimpilot"

    # LLM providers (used from Phase 2)
    anthropic_api_key: SecretStr | None = None
    groq_api_key: SecretStr | None = None
    reasoning_model: str = "claude-sonnet-5-5"
    cheap_model: str = "llama-3.3-70b-versatile"

    # Observability (used from Phase 2)
    langfuse_host: str = "http://localhost:3000"
    langfuse_public_key: str | None = None
    langfuse_secret_key: SecretStr | None = None

    # Per-claim budgets (enforced from Phase 5)
    max_llm_calls_per_claim: int = Field(default=12, ge=1)
    max_tokens_per_claim: int = Field(default=60_000, ge=1000)
    usd_to_inr: Decimal = Decimal("84.0")

    # Storage
    document_store_dir: str = "data/uploads"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
