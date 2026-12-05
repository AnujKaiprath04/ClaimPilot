"""Provider-agnostic LLM interface.

Agents talk to `LLMClient.complete(request, model_spec)`. Model specs are
`"<provider>:<model>"` strings from config (e.g. `anthropic:claude-opus-5-5`,
`groq:llama-3.3-70b-versatile`), so swapping a model is a config change.
Every response is plain JSON text; callers validate it with Pydantic.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Literal, Protocol

from claimpilot.observability.tracing import get_tracer

Role = Literal["user", "assistant"]


@dataclass(frozen=True, slots=True)
class TextPart:
    text: str


@dataclass(frozen=True, slots=True)
class ImagePart:
    media_type: str
    data: bytes

    def b64(self) -> str:
        return base64.standard_b64encode(self.data).decode("ascii")


Part = TextPart | ImagePart


@dataclass(frozen=True, slots=True)
class Message:
    role: Role
    parts: tuple[Part, ...]

    @classmethod
    def user(cls, *parts: Part | str) -> Message:
        return cls("user", tuple(TextPart(p) if isinstance(p, str) else p for p in parts))

    @classmethod
    def assistant(cls, text: str) -> Message:
        return cls("assistant", (TextPart(text),))

    @property
    def has_image(self) -> bool:
        return any(isinstance(p, ImagePart) for p in self.parts)


@dataclass(frozen=True, slots=True)
class LLMRequest:
    system: str
    messages: tuple[Message, ...]
    json_schema: dict[str, Any]
    schema_name: str
    max_tokens: int = 8000
    purpose: str = ""
    """Free-text label for traces and cost reports, e.g. 'extract/hospital_bill'."""


@dataclass(frozen=True, slots=True)
class LLMResponse:
    text: str
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    latency_ms: int
    cost_inr: Decimal
    stop_reason: str = ""
    raw_id: str = ""

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens


class LLMError(RuntimeError):
    """A provider call failed (network, auth, refusal, truncated output)."""


class Provider(Protocol):
    name: str

    def complete(self, request: LLMRequest, model: str) -> LLMResponse: ...


@dataclass(frozen=True, slots=True)
class ModelSpec:
    provider: str
    model: str

    @classmethod
    def parse(cls, spec: str) -> ModelSpec:
        provider, sep, model = spec.partition(":")
        if not sep or not provider or not model:
            raise ValueError(f"model spec must look like 'provider:model', got {spec!r}")
        return cls(provider, model)

    def __str__(self) -> str:
        return f"{self.provider}:{self.model}"


@dataclass(slots=True)
class LLMClient:
    """Routes requests to the provider named in the model spec."""

    providers: dict[str, Provider] = field(default_factory=dict)

    def register(self, provider: Provider) -> None:
        self.providers[provider.name] = provider

    def complete(self, request: LLMRequest, model_spec: str) -> LLMResponse:
        spec = ModelSpec.parse(model_spec)
        provider = self.providers.get(spec.provider)
        if provider is None:
            raise LLMError(f"no provider registered for {spec.provider!r} (missing API key?)")
        with get_tracer().generation(request, model_spec) as generation:
            try:
                response = provider.complete(request, spec.model)
            except BaseException as e:
                generation.fail(e)
                raise
            generation.finish(response)
            return response
