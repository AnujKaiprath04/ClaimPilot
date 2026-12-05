"""Migration health: applies cleanly, round-trips, and matches the ORM models."""

from __future__ import annotations

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Engine, inspect, text

from claimpilot.db.models import Base

from ..conftest import run_alembic

pytestmark = pytest.mark.db

EXPECTED_TABLES = {
    "users",
    "policies",
    "claims",
    "documents",
    "extracted_fields",
    "agent_steps",
    "review_actions",
    "policy_clauses",
    "audit_log",
}


def test_all_tables_created(migrated_engine: Engine) -> None:
    assert set(inspect(migrated_engine).get_table_names()) >= EXPECTED_TABLES


def test_pgvector_extension_enabled(migrated_engine: Engine) -> None:
    with migrated_engine.connect() as conn:
        assert conn.scalar(text("SELECT extversion FROM pg_extension WHERE extname='vector'"))


def test_models_match_migrations(migrated_engine: Engine) -> None:
    with migrated_engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == [], f"models drifted from migrations: {diff}"


def test_downgrade_then_upgrade_round_trip(migrated_engine: Engine, db_url: str) -> None:
    run_alembic(db_url, "downgrade", "base")
    assert "claims" not in inspect(migrated_engine).get_table_names()
    run_alembic(db_url, "upgrade", "head")
    assert set(inspect(migrated_engine).get_table_names()) >= EXPECTED_TABLES
