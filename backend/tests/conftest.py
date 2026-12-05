"""Shared fixtures. DB tests use TEST_DATABASE_URL and are skipped if Postgres is down."""

from __future__ import annotations

import os
from argparse import Namespace
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_TEST_DB = "postgresql+psycopg://claimpilot:claimpilot@localhost:5432/claimpilot_test"


def _test_db_url() -> str:
    return os.environ.get("TEST_DATABASE_URL", DEFAULT_TEST_DB)


def run_alembic(url: str, action: str, revision: str) -> None:
    """Run an alembic command against `url` (passed to env.py as `-x url=...`)."""
    cfg = Config(str(ROOT / "alembic.ini"), cmd_opts=Namespace(x=[f"url={url}"]))
    getattr(command, action)(cfg, revision)


@pytest.fixture(scope="session")
def db_url() -> str:
    return _test_db_url()


@pytest.fixture(scope="session")
def migrated_engine(db_url: str) -> Iterator[Engine]:
    engine = create_engine(db_url)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except OperationalError:
        pytest.skip(f"Postgres not reachable at {db_url}; run `make db-up`")
    run_alembic(db_url, "downgrade", "base")
    run_alembic(db_url, "upgrade", "head")
    yield engine
    engine.dispose()


@pytest.fixture
def db_session(migrated_engine: Engine) -> Iterator[Session]:
    """A session inside an outer transaction that is always rolled back."""
    with migrated_engine.connect() as conn:
        trans = conn.begin()
        session = Session(bind=conn, join_transaction_mode="create_savepoint")
        try:
            yield session
        finally:
            session.close()
            trans.rollback()
