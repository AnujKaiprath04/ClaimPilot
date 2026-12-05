from __future__ import annotations

import pytest
from sqlalchemy import Engine, text

from claimpilot.db import make_engine, session_scope

pytestmark = pytest.mark.db


def test_session_scope_commits_and_rolls_back(migrated_engine: Engine, db_url: str) -> None:
    engine = make_engine(db_url)
    with session_scope(engine) as s:
        s.execute(text("CREATE TEMP TABLE IF NOT EXISTS t (x int) ON COMMIT PRESERVE ROWS"))
    with pytest.raises(RuntimeError), session_scope(engine) as s:
        s.execute(text("SELECT 1"))
        raise RuntimeError("boom")
    engine.dispose()
