"""Run the API with a scripted LLM, so the web app can be tried without API keys.

    make demo        # API on :8000; then `make web` for the UI on :5173

Only the synthetic claims in data/synthetic work: when a claim is uploaded, its
documents are matched (by content hash) to a synthetic claim and the "LLM"
answers from that claim's answer key. Everything else is the real pipeline:
OCR, PII masking, schema validation, policy rules and retrieval, the fraud
model, routing, the database, the audit log and live progress events.

Refuses to start unless APP_ENV is local: it must never run in production.
"""

from __future__ import annotations

import argparse
import hashlib
import logging
import sys
import threading
from pathlib import Path
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver

from claimpilot.app.main import build_context, create_app
from claimpilot.config import Settings
from claimpilot.db.session import make_engine, session_scope
from claimpilot.domain import SyntheticClaim
from claimpilot.evaluation.extraction import load_claims
from claimpilot.evaluation.pipeline import Oracle, claim_input
from claimpilot.fraud.history_db import DbClaimHistory
from claimpilot.graph.factory import build_services, make_checkpointer
from claimpilot.graph.pipeline import ClaimGraph, Services
from claimpilot.graph.recorder import DbRecorder
from claimpilot.graph.state import ClaimInput, ClaimState
from claimpilot.llm import FakeProvider, LLMClient
from claimpilot.observability import configure_tracing

log = logging.getLogger(__name__)


def _sha256(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class DemoGraph(ClaimGraph):
    """ClaimGraph whose oracle is pointed at the synthetic claim being processed.

    The oracle holds one claim at a time, so claims are processed one after
    another (a lock), which is fine for a demo."""

    def __init__(
        self,
        services: Services,
        checkpointer: BaseCheckpointSaver[Any],
        *,
        oracle: Oracle,
        claims: dict[str, SyntheticClaim],
    ):
        super().__init__(services, checkpointer)
        self.oracle = oracle
        self.by_hash = claims
        self.lock = threading.Lock()

    def start(self, claim: ClaimInput) -> ClaimState:
        matches = {self.by_hash.get(_sha256(d.path)) for d in claim.documents} - {None}
        if len(matches) != 1:
            raise LookupError(
                "demo mode only knows the synthetic claims in data/synthetic; "
                "upload the three documents of one claim from data/synthetic/documents"
            )
        with self.lock:
            (synthetic,) = matches
            if synthetic is None:
                raise LookupError("unknown documents")
            self.oracle.set(synthetic)
            return super().start(claim)


def index_documents(data_dir: Path) -> dict[str, SyntheticClaim]:
    index: dict[str, SyntheticClaim] = {}
    for c in load_claims(data_dir):
        for d in claim_input(c, data_dir).documents:
            index[_sha256(d.path)] = c
    return index


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--data-dir", type=Path, default=Path("data/synthetic"))
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)

    base = Settings()
    if base.app_env != "local":
        sys.stderr.write("Demo mode runs only with APP_ENV=local.\n")
        return 2
    if not (args.data_dir / "claims.jsonl").is_file():
        sys.stderr.write(f"No dataset at {args.data_dir}. Run `make generate` first.\n")
        return 2
    settings = base.model_copy(
        update={"cheap_model": "oracle:text", "reasoning_model": "oracle:vision"}
    )

    configure_tracing(settings)
    engine = make_engine(settings.database_url)

    def open_session():  # type: ignore[no-untyped-def]
        return session_scope(engine)

    oracle = Oracle()
    llm = LLMClient()
    llm.register(FakeProvider(name="oracle", responder=oracle))
    services = build_services(
        settings,
        llm=llm,
        recorder=DbRecorder(open_session, settings.review_sla_hours),
        fraud_history=DbClaimHistory(open_session),
    )
    graph = DemoGraph(
        services, make_checkpointer(settings), oracle=oracle, claims=index_documents(args.data_dir)
    )
    # One worker: the scripted LLM answers one claim at a time.
    app = create_app(context=build_context(settings, engine=engine, graph=graph), workers=1)

    import uvicorn  # noqa: PLC0415

    log.warning("DEMO MODE: answers come from the synthetic answer key, not a real LLM")
    uvicorn.run(app, host="127.0.0.1", port=args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
