"""Llama on Groq for cheap text-only steps. JSON mode + schema in the prompt."""

from __future__ import annotations

import json
import time
from decimal import Decimal
from typing import Any

import groq

from claimpilot.llm.base import LLMError, LLMRequest, LLMResponse, TextPart
from claimpilot.llm.pricing import cost_inr

SCHEMA_INSTRUCTION = (
    "\n\nRespond with a single JSON object only, no prose. It must validate against "
    "this JSON Schema:\n{schema}"
)


class GroqProvider:
    name = "groq"

    def __init__(self, api_key: str | None, usd_to_inr: Decimal, client: groq.Groq | None = None):
        self._client = client or groq.Groq(api_key=api_key, max_retries=2, timeout=60.0)
        self._usd_to_inr = usd_to_inr

    def complete(self, request: LLMRequest, model: str) -> LLMResponse:
        if any(m.has_image for m in request.messages):
            raise LLMError("groq provider is text-only; route image requests to a vision model")
        system = request.system + SCHEMA_INSTRUCTION.format(
            schema=json.dumps(request.json_schema, separators=(",", ":"))
        )
        messages: list[dict[str, Any]] = [{"role": "system", "content": system}]
        for m in request.messages:
            text = "\n".join(p.text for p in m.parts if isinstance(p, TextPart))
            messages.append({"role": m.role, "content": text})

        started = time.perf_counter()
        try:
            response = self._client.chat.completions.create(  # type: ignore[call-overload]
                model=model,
                messages=messages,
                temperature=0,
                max_tokens=request.max_tokens,
                response_format={"type": "json_object"},
            )
        except groq.APIConnectionError as e:
            raise LLMError(f"groq connection error: {e}") from e
        except groq.APIStatusError as e:
            raise LLMError(f"groq {e.status_code}: {e.message}") from e
        latency = int((time.perf_counter() - started) * 1000)

        choice = response.choices[0]
        if choice.finish_reason == "length":
            raise LLMError("groq output truncated at max_tokens")
        usage = response.usage
        in_tok = usage.prompt_tokens if usage else 0
        out_tok = usage.completion_tokens if usage else 0
        return LLMResponse(
            text=choice.message.content or "",
            provider=self.name,
            model=model,
            input_tokens=in_tok,
            output_tokens=out_tok,
            latency_ms=latency,
            cost_inr=cost_inr(f"{self.name}:{model}", in_tok, out_tok, self._usd_to_inr),
            stop_reason=str(choice.finish_reason or ""),
            raw_id=response.id,
        )
