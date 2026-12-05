"""FastAPI app factory.

    uv run uvicorn claimpilot.app.main:app --reload     # http://localhost:8000/docs

Every route lives under /api. Uploads put a job on the claim queue (Postgres).
With WORKER_MODE=embedded (local) the API process also runs the workers; with
WORKER_MODE=external (AWS) separate `python -m claimpilot.worker` processes do.
"""

from __future__ import annotations

import threading
from collections.abc import AsyncIterator
from concurrent.futures import Executor
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.routing import APIRoute
from sqlalchemy import Engine, text

from claimpilot.app import service
from claimpilot.app.context import AppContext
from claimpilot.app.jobs import Worker
from claimpilot.app.ratelimit import RateLimiter
from claimpilot.app.routers import auth, claims, ops, review
from claimpilot.app.storage import DocumentStore, make_store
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
    store: DocumentStore | None = None,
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
    ctx = AppContext(
        settings=settings,
        engine=engine,
        graph=graph,
        store=store or make_store(settings),
        executor=executor,
    )
    ctx.worker = make_worker(ctx)
    ctx.login_limiter = RateLimiter(settings.login_rate_per_minute, 60)
    ctx.upload_limiter = RateLimiter(settings.upload_rate_per_hour, 3600)
    return ctx


def make_worker(ctx: AppContext, name: str | None = None) -> Worker:
    s = ctx.settings
    return Worker(
        ctx.session,
        lambda claim_number, attempt: service.process(ctx, claim_number, attempt),
        lease_seconds=s.job_lease_seconds,
        poll_seconds=s.job_poll_seconds,
        name=name,
    )


def start_workers(ctx: AppContext, n: int) -> tuple[list[Worker], list[threading.Thread]]:
    workers = [make_worker(ctx) for _ in range(n)]
    threads = [
        threading.Thread(target=w.run_forever, name=f"claim-worker-{i}", daemon=True)
        for i, w in enumerate(workers)
    ]
    for t in threads:
        t.start()
    return workers, threads


def stop_workers(workers: list[Worker], threads: list[threading.Thread], timeout: float) -> None:
    for w in workers:
        w.stop.set()
    for t in threads:
        t.join(timeout)


def create_app(
    settings: Settings | None = None,
    *,
    context: AppContext | None = None,
    workers: int | None = None,
) -> FastAPI:
    """`workers`: claim worker threads to run inside this process. By default that is
    `WORKER_THREADS` in embedded mode, and none when a context is injected (tests drive
    the queue themselves)."""
    settings = settings or (context.settings if context else get_settings())
    if workers is None:
        embedded = context is None and settings.worker_mode == "embedded"
        workers = settings.worker_threads if embedded else 0

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if context is None:
            configure_tracing(settings)
        ctx = app.state.ctx = context or build_context(settings)
        running: list[Worker] = []
        threads: list[threading.Thread] = []
        if workers:
            running, threads = start_workers(ctx, workers)
        yield
        stop_workers(running, threads, timeout=5)
        get_tracer().flush()
        if ctx.executor is not None:
            ctx.executor.shutdown(wait=False, cancel_futures=True)

    app = FastAPI(
        title="ClaimPilot API",
        version="0.9.0",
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
        """Liveness: the process is serving requests."""
        return {"status": "ok"}

    @app.get(f"{API_PREFIX}/ready", tags=["ops"])
    def ready() -> dict[str, str]:
        """Readiness (load balancer health check): the database answers."""
        try:
            with app.state.ctx.engine.connect() as conn:
                conn.execute(text("SELECT 1"))
        except Exception as e:
            raise HTTPException(503, "database unavailable") from e
        return {"status": "ready"}

    return app


def __getattr__(name: str) -> FastAPI:
    """`claimpilot.app.main:app` for uvicorn, built on first use (not at import)."""
    if name == "app":
        return create_app()
    raise AttributeError(name)
