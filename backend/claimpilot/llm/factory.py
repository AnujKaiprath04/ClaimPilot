"""Build an LLMClient from settings. Providers without an API key are not registered."""

from __future__ import annotations

from claimpilot.config import Settings
from claimpilot.llm.base import LLMClient


def build_client(settings: Settings) -> LLMClient:
    client = LLMClient()
    if settings.anthropic_api_key is not None:
        from claimpilot.llm.anthropic_provider import AnthropicProvider  # noqa: PLC0415

        client.register(
            AnthropicProvider(settings.anthropic_api_key.get_secret_value(), settings.usd_to_inr)
        )
    if settings.groq_api_key is not None:
        from claimpilot.llm.groq_provider import GroqProvider  # noqa: PLC0415

        client.register(GroqProvider(settings.groq_api_key.get_secret_value(), settings.usd_to_inr))
    return client
