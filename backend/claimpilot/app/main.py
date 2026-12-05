"""FastAPI app factory.

    uv run uvicorn claimpilot.app.main:app --reload     # http://localhost:8000/docs

Every route lives under /api. Claims are processed by a small thread pool in the
API process (a queue and separate workers come with the AWS deployment).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from concurrent.futures import Executor, ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.routing import APIRoute
from sqlalchemy import Engine

from claimpilot.app.context import AppContext
from claimpilot.app.routers import auth, claims, ops, review
from claimpilot.app.storage import DocumentStore
from claimpilot.config import Settings, get_settings
from claimpilot.db.session import make_engine, session_scope
from claimpilot.fraud.history_db import DbClaimHistory
from claimpilot.graph.factory import build_graph
from claimpilot.graph.pipeline import ClaimGraph
from claimpilot.graph.recorder import DbRecorder
from claimpilot.observability import configure_tracing, get_tracer

API_PREFIX = "/api"


def _operation_id(route: APIRoute) -> str:
    """Stable, readable operation ids (they become the TypeScript client's names)."""
    return route.name


def build_context(
    settings: Settings,
    *,
    engine: Engine | None = None,
    graph: ClaimGraph | None = None,
    executor: Executor | None = None,
) -> AppContext:
    engine = engine or make_engine(settings.database_url)

    def open_session():  # type: ignore[no-untyped-def]
        return session_scope(engine)

    if graph is None:
        graph = build_graph(
            settings,
            recorder=DbRecorder(open_session, settings.review_sla_hours),
            fraud_history=DbClaimHistory(open_session),
        )
    return AppContext(
        settings=settings,
        engine=engine,
        graph=graph,
        store=DocumentStore(Path(settings.document_store_dir)),
        executor=executor
        or ThreadPoolExecutor(settings.worker_threads, thread_name_prefix="claim"),
    )


def create_app(settings: Settings | None = None, *, context: AppContext | None = None) -> FastAPI:
    settings = settings or (context.settings if context else get_settings())

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if context is None:
            configure_tracing(settings)
        app.state.ctx = context or build_context(settings)
        yield
        get_tracer().flush()
        app.state.ctx.executor.shutdown(wait=False, cancel_futures=True)

    app = FastAPI(
        title="ClaimPilot API",
        version="0.6.0",
        description="Agentic health-insurance claims processing (synthetic data only).",
        lifespan=lifespan,
        generate_unique_id_function=_operation_id,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_methods=["GET", "POST"],
        allow_headers=["Authorization", "Content-Type", "Last-Event-ID"],
    )
    for r in (auth.router, claims.router, review.router, ops.router):
        app.include_router(r, prefix=API_PREFIX)

    @app.get(f"{API_PREFIX}/health", tags=["ops"])
    def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


def __getattr__(name: str) -> FastAPI:
    """`claimpilot.app.main:app` for uvicorn, built on first use (not at import)."""
    if name == "app":
        return create_app()
    raise AttributeError(name)
