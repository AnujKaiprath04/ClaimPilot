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

from claimgen.dataset import GenerationConfig, generate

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


# ------------------------------------------------------------- synthetic documents
@pytest.fixture(scope="session")
def digital_dataset(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """12 claims rendered as clean PDFs (no OCR needed, fast)."""
    out = tmp_path_factory.mktemp("digital")
    generate(GenerationConfig(n=12, seed=3, scan_rate=0.0, low_quality_rate=0.0), out)
    return out


@pytest.fixture(scope="session")
def scanned_dataset(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """12 claims rendered as degraded scans (readable quality). Tests OCR only a few."""
    out = tmp_path_factory.mktemp("scanned")
    generate(GenerationConfig(n=12, seed=4, scan_rate=1.0, low_quality_rate=0.0), out)
    return out


@pytest.fixture(scope="session")
def label_dataset(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """60 claims, labels only (no rendering): every scenario, fast."""
    out = tmp_path_factory.mktemp("labels")
    generate(GenerationConfig(n=60, seed=11, render=False), out)
    return out
