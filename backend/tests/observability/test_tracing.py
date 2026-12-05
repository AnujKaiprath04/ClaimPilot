"""Tracing: a claim run becomes one Langfuse trace with node spans and LLM generations.

Uses the real Langfuse SDK with an in-memory OpenTelemetry exporter, so the
spans are exactly what would be sent, without a Langfuse server."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from langfuse import Langfuse
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from claimpilot.config import Settings
from claimpilot.evaluation.extraction import load_claims
from claimpilot.evaluation.pipeline import Oracle, claim_input
from claimpilot.graph.factory import build_services
from claimpilot.graph.pipeline import ClaimGraph
from claimpilot.llm import FakeProvider, LLMClient
from claimpilot.observability import LangfuseTracer, NoopTracer, configure_tracing, set_tracer


@pytest.fixture
def exporter() -> Iterator[InMemorySpanExporter]:
    yield InMemorySpanExporter()


def _tracer(exporter: InMemorySpanExporter, capture: bool) -> LangfuseTracer:
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    client = Langfuse(
        public_key=f"pk-test-{capture}",  # the SDK keeps one client per key
        secret_key="sk-test",
        base_url="http://langfuse.invalid",
        tracer_provider=provider,
        span_exporter=exporter,
        flush_at=1,
    )
    return LangfuseTracer(client, capture_content=capture)


def _run_claim(digital_dataset: Path) -> None:
    oracle = Oracle()
    llm = LLMClient()
    llm.register(FakeProvider(name="oracle", responder=oracle))
    settings = Settings.model_validate(
        {"cheap_model": "oracle:text", "reasoning_model": "oracle:vision"}
    )
    graph = ClaimGraph(build_services(settings, llm=llm))
    claim = next(c for c in load_claims(digital_dataset) if c.label.scenario == "clean")
    oracle.set(claim)
    graph.start(claim_input(claim, digital_dataset))


@pytest.mark.parametrize("capture", [False, True])
def test_a_claim_run_is_one_trace(
    digital_dataset: Path, exporter: InMemorySpanExporter, capture: bool
) -> None:
    tracer = _tracer(exporter, capture)
    previous = set_tracer(tracer)
    try:
        _run_claim(digital_dataset)
        tracer.flush()
    finally:
        set_tracer(previous)

    spans = exporter.get_finished_spans()
    names = [s.name for s in spans]
    assert "claim.start" in names
    assert {"extract", "policy", "fraud", "decide", "explain"} <= set(names)
    assert len({s.context.trace_id for s in spans}) == 1, "every span belongs to the claim's trace"

    by_id = {s.context.span_id: s for s in spans}
    root = next(s for s in spans if s.name == "claim.start")
    for node in ("extract", "policy", "fraud"):
        span = next(s for s in spans if s.name == node)
        assert span.parent is not None and span.parent.span_id == root.context.span_id

    generations = [
        s for s in spans if (s.attributes or {}).get("langfuse.observation.type") == "generation"
    ]
    assert generations, "LLM calls are traced"
    for g in generations:
        attrs: dict[str, Any] = dict(g.attributes or {})
        assert attrs.get("langfuse.observation.model.name", "").startswith("oracle:")
        assert "input" in str(attrs.get("langfuse.observation.usage_details", ""))
        assert ("langfuse.observation.input" in attrs) is capture
        parent = by_id.get(g.parent.span_id) if g.parent else None
        assert parent is not None and parent.name in {"extract", "policy", "explain"}


def test_tracing_stays_off_without_keys() -> None:
    previous = set_tracer(NoopTracer())
    try:
        on_without_keys = Settings.model_validate(
            {"tracing_enabled": True, "langfuse_public_key": None}
        )
        assert isinstance(configure_tracing(on_without_keys), NoopTracer)
        assert isinstance(
            configure_tracing(Settings.model_validate({"tracing_enabled": False})), NoopTracer
        )
    finally:
        set_tracer(previous)
