"""Load the policy wording into Postgres: parse, embed, replace the product's clauses.

    uv run python -m claimpilot.rag.ingest [--wording data/policy/arogya_sanjeevani_v1.md]

Idempotent: re-running replaces the product's clauses in one transaction.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from claimpilot.config import Settings
from claimpilot.db.session import make_engine
from claimpilot.rag.embed import default_embedder
from claimpilot.rag.store import PgClauseStore
from claimpilot.rag.wording import DEFAULT_WORDING, load_wording


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wording", type=Path, default=DEFAULT_WORDING)
    parser.add_argument("--database-url", default=None)
    args = parser.parse_args(argv)

    wording = load_wording(args.wording)
    embedder = default_embedder()
    vectors = embedder.embed([c.embedding_text() for c in wording.clauses])
    engine = make_engine(args.database_url or Settings().database_url)
    store = PgClauseStore(engine, wording.product_code, embedder.name)
    n = store.save(wording.clauses, vectors)
    sys.stdout.write(f"Ingested {n} clauses of {wording.product_code} with {embedder.name}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
