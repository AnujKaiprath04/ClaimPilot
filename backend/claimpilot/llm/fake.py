"""Deterministic in-memory provider for tests and offline runs."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal

from claimpilot.llm.base import LLMRequest, LLMResponse

Responder = Callable[[LLMRequest, str], str]


@dataclass
class FakeProvider:
    """Answers with a scripted queue of strings, or a function of the request."""

    name: str = "fake"
    script: list[str] = field(default_factory=list)
    responder: Responder | None = None
    calls: list[tuple[LLMRequest, str]] = field(default_factory=list)
    tokens_per_call: tuple[int, int] = (1000, 200)

    def complete(self, request: LLMRequest, model: str) -> LLMResponse:
        self.calls.append((request, model))
        if self.responder is not None:
            text = self.responder(request, model)
        elif self.script:
            text = self.script.pop(0)
        else:
            raise AssertionError("FakeProvider ran out of scripted responses")
        in_tok, out_tok = self.tokens_per_call
        return LLMResponse(
            text=text,
            provider=self.name,
            model=model,
            input_tokens=in_tok,
            output_tokens=out_tok,
            latency_ms=1,
            cost_inr=Decimal("0.0100"),
        )
