"""LLM access behind one provider-agnostic interface."""

from claimpilot.llm.base import (
    ImagePart,
    LLMClient,
    LLMError,
    LLMRequest,
    LLMResponse,
    Message,
    ModelSpec,
    Provider,
    TextPart,
)
from claimpilot.llm.factory import build_client
from claimpilot.llm.fake import FakeProvider

__all__ = [
    "FakeProvider",
    "ImagePart",
    "LLMClient",
    "LLMError",
    "LLMRequest",
    "LLMResponse",
    "Message",
    "ModelSpec",
    "Provider",
    "TextPart",
    "build_client",
]
