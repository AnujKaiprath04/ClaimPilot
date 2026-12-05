"""Claude via the official Anthropic SDK, with structured JSON output."""

from __future__ import annotations

import time
from decimal import Decimal
from typing import Any

import anthropic

from claimpilot.llm.base import ImagePart, LLMError, LLMRequest, LLMResponse, Message, TextPart
from claimpilot.llm.pricing import cost_inr


def _content(message: Message) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    for part in message.parts:
        if isinstance(part, ImagePart):  # images go before text, as recommended
            blocks.insert(
                0,
                {
                    "type": "image",
                    "source": {"type": "base64", "media_type": part.media_type, "data": part.b64()},
                },
            )
        elif isinstance(part, TextPart):
            blocks.append({"type": "text", "text": part.text})
    return blocks


class AnthropicProvider:
    name = "anthropic"

    def __init__(
        self,
        api_key: str | None,
        usd_to_inr: Decimal,
        effort: str = "low",
        client: anthropic.Anthropic | None = None,
    ) -> None:
        self._client = client or anthropic.Anthropic(api_key=api_key, max_retries=2, timeout=120.0)
        self._usd_to_inr = usd_to_inr
        self._effort = effort

    def complete(self, request: LLMRequest, model: str) -> LLMResponse:
        started = time.perf_counter()
        try:
            response = self._client.messages.create(  # type: ignore[call-overload]
                model=model,
                max_tokens=request.max_tokens,
                system=request.system,
                messages=[{"role": m.role, "content": _content(m)} for m in request.messages],
                output_config={
                    "effort": self._effort,  # extraction is reading, not deep reasoning
                    "format": {"type": "json_schema", "schema": request.json_schema},
                },
            )
        except anthropic.APIConnectionError as e:
            raise LLMError(f"anthropic connection error: {e}") from e
        except anthropic.APIStatusError as e:
            raise LLMError(f"anthropic {e.status_code}: {e.message}") from e
        latency = int((time.perf_counter() - started) * 1000)

        if response.stop_reason == "refusal":
            raise LLMError("anthropic refused the request")
        if response.stop_reason == "max_tokens":
            raise LLMError("anthropic output truncated at max_tokens")
        text = next((b.text for b in response.content if b.type == "text"), "")
        usage = response.usage
        return LLMResponse(
            text=text,
            provider=self.name,
            model=model,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            latency_ms=latency,
            cost_inr=cost_inr(
                f"{self.name}:{model}", usage.input_tokens, usage.output_tokens, self._usd_to_inr
            ),
            stop_reason=str(response.stop_reason or ""),
            raw_id=response.id,
        )
