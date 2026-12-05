"""Tracing: one trace per claim run, a span per graph node, a generation per LLM call.

Off by default (`TRACING_ENABLED=false`): every hook is then a no-op that costs
nothing. With tracing on, traces go to Langfuse (self-hosted by `make up`).

What leaves the process:
- always: names, model, token counts, cost (rupees, and US dollars for
  Langfuse's cost views), latency, status, prompt id, claim and run ids;
- prompts and outputs only with `TRACING_CAPTURE_CONTENT=true`. They are
  already PII-masked before any LLM call, but the default is still to keep
  document content out of a second system.

The tracer is process-wide (`configure_tracing` at start-up, `get_tracer`
where it is used) because the hooks sit in shared code: the LLM client and
the graph's node wrapper. Nested spans find their parent through
OpenTelemetry's context, which LangGraph carries into its worker threads.
"""

from __future__ import annotations

import atexit
import logging
from collections.abc import Iterator
from contextlib import AbstractContextManager, ExitStack, contextmanager, nullcontext
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from claimpilot.config import Settings
    from claimpilot.llm.base import LLMRequest, LLMResponse

log = logging.getLogger(__name__)


class Generation(Protocol):
    def finish(self, response: LLMResponse) -> None: ...
    def fail(self, error: BaseException) -> None: ...


class Tracer(Protocol):
    def claim_run(
        self, claim_id: str, run_id: str, *, action: str, tags: list[str] | None = None
    ) -> AbstractContextManager[None]: ...
    def node(self, name: str) -> AbstractContextManager[None]: ...
    def generation(
        self, request: LLMRequest, model_spec: str
    ) -> AbstractContextManager[Generation]: ...
    def flush(self) -> None: ...


class _NoopGeneration:
    def finish(self, response: LLMResponse) -> None:
        pass

    def fail(self, error: BaseException) -> None:
        pass


class NoopTracer:
    """Tracing switched off."""

    def claim_run(
        self, claim_id: str, run_id: str, *, action: str, tags: list[str] | None = None
    ) -> AbstractContextManager[None]:
        return nullcontext()

    def node(self, name: str) -> AbstractContextManager[None]:
        return nullcontext()

    def generation(
        self, request: LLMRequest, model_spec: str
    ) -> AbstractContextManager[Generation]:
        return nullcontext(_NoopGeneration())

    def flush(self) -> None:
        pass


def _request_content(request: LLMRequest) -> list[dict[str, Any]]:
    """Messages as text; images are replaced by a placeholder (never uploaded)."""
    out: list[dict[str, Any]] = [{"role": "system", "content": request.system}]
    for m in request.messages:
        parts = [
            getattr(p, "text", None) or f"<image {getattr(p, 'media_type', '')}>" for p in m.parts
        ]
        out.append({"role": m.role, "content": "\n".join(parts)})
    return out


class _LangfuseGeneration:
    def __init__(self, observation: Any, capture_content: bool, usd_to_inr: Decimal) -> None:
        self.observation = observation
        self.capture_content = capture_content
        self.usd_to_inr = usd_to_inr

    def finish(self, response: LLMResponse) -> None:
        usd = float(response.cost_inr / self.usd_to_inr) if self.usd_to_inr else 0.0
        self.observation.update(
            output=response.text if self.capture_content else None,
            usage_details={"input": response.input_tokens, "output": response.output_tokens},
            cost_details={"total": usd},
            metadata={
                "cost_inr": str(response.cost_inr),
                "latency_ms": response.latency_ms,
                "stop_reason": response.stop_reason,
            },
        )

    def fail(self, error: BaseException) -> None:
        self.observation.update(
            level="ERROR", status_message=f"{type(error).__name__}: {error}"[:500]
        )


class LangfuseTracer:
    """Sends traces to Langfuse. `client` is a `langfuse.Langfuse` (or a test double)."""

    def __init__(
        self,
        client: Any,
        *,
        capture_content: bool = False,
        usd_to_inr: Decimal = Decimal("88"),
        environment: str = "local",
    ) -> None:
        self.client = client
        self.capture_content = capture_content
        self.usd_to_inr = usd_to_inr
        self.environment = environment

    @classmethod
    def from_settings(cls, settings: Settings) -> LangfuseTracer:
        from langfuse import Langfuse  # noqa: PLC0415

        secret = settings.langfuse_secret_key
        client = Langfuse(
            public_key=settings.langfuse_public_key,
            secret_key=secret.get_secret_value() if secret else None,
            base_url=settings.langfuse_host,
            environment=settings.app_env,
        )
        return cls(
            client,
            capture_content=settings.tracing_capture_content,
            usd_to_inr=settings.usd_to_inr,
            environment=settings.app_env,
        )

    @contextmanager
    def claim_run(
        self, claim_id: str, run_id: str, *, action: str, tags: list[str] | None = None
    ) -> Iterator[None]:
        from langfuse import propagate_attributes  # noqa: PLC0415

        # One trace per graph run; the claim id groups a claim's runs (start,
        # then resume after review) into one Langfuse session.
        trace_id = self.client.create_trace_id(seed=f"{run_id}:{action}")
        with ExitStack() as stack:
            stack.enter_context(
                propagate_attributes(
                    session_id=claim_id,
                    trace_name=f"claim.{action}",
                    tags=["claimpilot", action, *(tags or [])],
                    metadata={"claim_id": claim_id, "run_id": run_id},
                )
            )
            stack.enter_context(
                self.client.start_as_current_observation(
                    trace_context={"trace_id": trace_id},
                    name=f"claim.{action}",
                    as_type="chain",
                    metadata={"claim_id": claim_id, "run_id": run_id},
                )
            )
            yield

    def node(self, name: str) -> AbstractContextManager[None]:
        @contextmanager
        def span() -> Iterator[None]:
            with self.client.start_as_current_observation(name=name, as_type="agent"):
                yield

        return span()

    @contextmanager
    def generation(self, request: LLMRequest, model_spec: str) -> Iterator[Generation]:
        with self.client.start_as_current_observation(
            name=request.purpose or request.schema_name or "llm",
            as_type="generation",
            model=model_spec,
            input=_request_content(request) if self.capture_content else None,
            metadata={"schema": request.schema_name, "prompt": request.purpose},
            model_parameters={"max_tokens": request.max_tokens},
        ) as observation:
            yield _LangfuseGeneration(observation, self.capture_content, self.usd_to_inr)

    def flush(self) -> None:
        self.client.flush()


_tracer: Tracer = NoopTracer()


def get_tracer() -> Tracer:
    return _tracer


def set_tracer(tracer: Tracer) -> Tracer:
    """Install a tracer; returns the previous one (tests restore it)."""
    global _tracer
    previous, _tracer = _tracer, tracer
    return previous


def configure_tracing(settings: Settings) -> Tracer:
    """Turn tracing on if configured. Never fails start-up: a bad setup logs and stays off."""
    if not settings.tracing_enabled:
        set_tracer(NoopTracer())
        return get_tracer()
    if not (settings.langfuse_public_key and settings.langfuse_secret_key):
        log.warning("TRACING_ENABLED is set but the Langfuse keys are missing; tracing stays off")
        set_tracer(NoopTracer())
        return get_tracer()
    try:
        tracer = LangfuseTracer.from_settings(settings)
        set_tracer(tracer)
        # Short-lived runs (evals, scripts) would otherwise exit before the
        # background exporter sends the last spans.
        atexit.register(tracer.flush)
    except Exception:
        log.exception("could not start Langfuse tracing; continuing without it")
        set_tracer(NoopTracer())
    return get_tracer()
