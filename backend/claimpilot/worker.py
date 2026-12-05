"""Claim worker process: takes claims off the queue and runs them through the graph.

    uv run python -m claimpilot.worker          # or: make worker

Runs WORKER_THREADS workers in one process. On SIGTERM (a deploy, ECS scaling
in) it stops taking new claims and finishes the ones in progress; a claim
that is cut off anyway is taken again by another worker when its lease ends.
"""

from __future__ import annotations

import logging
import signal
import sys
import threading
from types import FrameType

from claimpilot.app.main import build_context, start_workers, stop_workers
from claimpilot.config import get_settings
from claimpilot.observability import configure_tracing, get_tracer

log = logging.getLogger("claimpilot.worker")


def main() -> int:
    settings = get_settings()
    logging.basicConfig(
        level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    configure_tracing(settings)
    ctx = build_context(settings)
    workers, threads = start_workers(ctx, settings.worker_threads)
    done = threading.Event()

    def on_signal(signum: int, _frame: FrameType | None) -> None:
        log.info("signal %s: finishing claims in progress, then stopping", signum)
        done.set()

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    log.info("%d claim workers running (%s)", len(workers), settings.app_env)
    done.wait()
    stop_workers(workers, threads, timeout=settings.job_lease_seconds)
    get_tracer().flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
