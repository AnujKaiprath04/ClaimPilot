from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from claimgen.dataset import load_claims
from claimpilot.agents.extract.agent import ExtractionAgent
from claimpilot.agents.extract.schemas import to_output
from claimpilot.domain import DocumentType, SyntheticClaim
from claimpilot.llm import FakeProvider, LLMClient, LLMRequest

Responder = Callable[[LLMRequest, str], str]


def truth(claim: SyntheticClaim) -> Responder:
    def respond(request: LLMRequest, model: str) -> str:
        doc = getattr(claim.documents, DocumentType(request.schema_name).value)
        return to_output(doc).model_dump_json()

    return respond


def make_agent(responder: Responder) -> tuple[ExtractionAgent, FakeProvider]:
    fake = FakeProvider(responder=responder)
    client = LLMClient()
    client.register(fake)
    agent = ExtractionAgent(llm=client, text_model="fake:text", vision_model="fake:vision")
    return agent, fake


def claim_files(root: Path, claim: SyntheticClaim) -> list[tuple[str, bytes]]:
    return [(Path(r.file_path).name, (root / r.file_path).read_bytes()) for r in claim.rendered]


@pytest.fixture(scope="session")
def digital_claims(digital_dataset: Path) -> list[SyntheticClaim]:
    return load_claims(digital_dataset / "claims.jsonl")
