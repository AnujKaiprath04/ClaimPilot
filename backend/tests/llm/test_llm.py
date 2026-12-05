from __future__ import annotations

import json
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest

from claimpilot.config import Settings
from claimpilot.llm import (
    FakeProvider,
    ImagePart,
    LLMClient,
    LLMError,
    LLMRequest,
    Message,
    ModelSpec,
    build_client,
)
from claimpilot.llm.anthropic_provider import AnthropicProvider
from claimpilot.llm.groq_provider import GroqProvider
from claimpilot.llm.pricing import cost_inr, is_priced

SCHEMA = {
    "type": "object",
    "properties": {"a": {"type": "integer"}},
    "required": ["a"],
    "additionalProperties": False,
}


def _request(*messages: Message) -> LLMRequest:
    return LLMRequest(
        system="sys",
        messages=messages or (Message.user("hi"),),
        json_schema=SCHEMA,
        schema_name="t",
        purpose="test",
    )


def test_model_spec_parse() -> None:
    spec = ModelSpec.parse("groq:openai/gpt-oss-20b")
    assert (spec.provider, spec.model) == ("groq", "openai/gpt-oss-20b")
    assert str(spec) == "groq:openai/gpt-oss-20b"
    for bad in ("claude", ":x", "x:"):
        with pytest.raises(ValueError, match="provider:model"):
            ModelSpec.parse(bad)


def test_client_routes_by_provider_and_reports_missing_key() -> None:
    client = LLMClient()
    fake = FakeProvider(script=['{"a": 1}'])
    client.register(fake)
    assert client.complete(_request(), "fake:m").text == '{"a": 1}'
    assert fake.calls[0][1] == "m"
    with pytest.raises(LLMError, match="missing API key"):
        client.complete(_request(), "anthropic:claude-opus-5-5")


def test_cost_in_rupees() -> None:
    # 1M input + 1M output on Opus 5.5 = $24 = Rs 2112 at 88/USD
    assert cost_inr("anthropic:claude-opus-5-5", 1_000_000, 1_000_000, Decimal(88)) == Decimal(
        "2112.0000"
    )
    assert cost_inr("unknown:model", 10, 10, Decimal(88)) == 0
    assert is_priced("groq:llama-3.3-70b-versatile")
    assert not is_priced("unknown:model")


def test_build_client_registers_only_configured_providers() -> None:
    none = build_client(Settings.model_validate({"anthropic_api_key": "", "groq_api_key": ""}))
    assert none.providers == {}
    both = build_client(
        Settings.model_validate({"anthropic_api_key": "sk-test", "groq_api_key": "gsk-test"})
    )
    assert set(both.providers) == {"anthropic", "groq"}


class _AnthropicStub:
    def __init__(self, stop_reason: str = "end_turn") -> None:
        self.kwargs: dict[str, Any] = {}
        self.stop_reason = stop_reason
        self.messages = self

    def create(self, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text='{"a": 1}')],
            stop_reason=self.stop_reason,
            id="msg_1",
            usage=SimpleNamespace(input_tokens=1000, output_tokens=100),
        )


def test_anthropic_provider_sends_schema_and_images_first() -> None:
    stub = _AnthropicStub()
    provider = AnthropicProvider(None, Decimal(88), client=stub)  # type: ignore[arg-type]
    msg = Message.user("read this", ImagePart("image/jpeg", b"\xff\xd8"))
    response = provider.complete(_request(msg), "claude-opus-5-5")
    assert response.text == '{"a": 1}'
    assert response.cost_inr == Decimal("0.5280")  # (1000*4 + 100*20)/1e6 USD * 88
    fmt = stub.kwargs["output_config"]["format"]
    assert fmt == {"type": "json_schema", "schema": SCHEMA}
    content = stub.kwargs["messages"][0]["content"]
    assert [b["type"] for b in content] == ["image", "text"]


@pytest.mark.parametrize("stop", ["refusal", "max_tokens"])
def test_anthropic_provider_rejects_unusable_stops(stop: str) -> None:
    provider = AnthropicProvider(None, Decimal(88), client=_AnthropicStub(stop))  # type: ignore[arg-type]
    with pytest.raises(LLMError):
        provider.complete(_request(), "claude-opus-5-5")


class _GroqStub:
    def __init__(self, finish: str = "stop") -> None:
        self.kwargs: dict[str, Any] = {}
        self.finish = finish
        self.chat = SimpleNamespace(completions=self)

    def create(self, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content='{"a": 2}'), finish_reason=self.finish
                )
            ],
            usage=SimpleNamespace(prompt_tokens=500, completion_tokens=50),
            id="cmpl_1",
        )


def test_groq_provider_puts_schema_in_system_prompt() -> None:
    stub = _GroqStub()
    provider = GroqProvider(None, Decimal(88), client=stub)  # type: ignore[arg-type]
    response = provider.complete(_request(), "llama-3.3-70b-versatile")
    assert json.loads(response.text) == {"a": 2}
    system = stub.kwargs["messages"][0]["content"]
    assert json.dumps(SCHEMA, separators=(",", ":")) in system
    assert stub.kwargs["response_format"] == {"type": "json_object"}


def test_groq_provider_is_text_only() -> None:
    provider = GroqProvider(None, Decimal(88), client=_GroqStub())  # type: ignore[arg-type]
    with pytest.raises(LLMError, match="text-only"):
        provider.complete(_request(Message.user(ImagePart("image/png", b"x"))), "m")
