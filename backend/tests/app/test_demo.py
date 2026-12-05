"""Demo mode: uploads are matched to their synthetic claim by content, never guessed."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest

from claimpilot.app import demo
from claimpilot.evaluation.extraction import load_claims
from claimpilot.evaluation.pipeline import Oracle, claim_input
from claimpilot.graph.pipeline import ClaimGraph
from claimpilot.graph.state import ClaimInput, DocumentRef


class _Recorder(demo.DemoGraph):
    """DemoGraph without the real graph: records which claim the oracle was given."""

    def __init__(self, claims: dict[str, Any]) -> None:
        import threading  # noqa: PLC0415

        self.oracle, self.by_hash, self.lock = Oracle(), claims, threading.Lock()
        self.started: list[str] = []

    def _run(self, claim: ClaimInput) -> Any:
        self.started.append(claim.claim_id)
        return {}


def test_uploads_are_matched_to_their_synthetic_claim(
    digital_dataset: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    index = demo.index_documents(digital_dataset)
    claims = load_claims(digital_dataset)
    assert len(set(index.values())) == len(claims)

    graph = _Recorder(index)
    monkeypatch.setattr(ClaimGraph, "start", lambda self, claim: self._run(claim))

    # A copy of the claim's files (as the upload store holds them) still matches.
    original = claim_input(claims[0], digital_dataset)
    copies = []
    for i, d in enumerate(original.documents):
        target = tmp_path / f"{i}-{d.file_name}"
        shutil.copy(d.path, target)
        copies.append(DocumentRef(file_name=d.file_name, path=str(target)))
    upload = original.model_copy(update={"claim_id": "CP-1", "documents": tuple(copies)})
    graph.start(upload)
    assert graph.started == ["CP-1"]
    assert graph.oracle.extract.claim == claims[0]

    # Documents from two different claims, or unknown files, are refused.
    other = claim_input(claims[1], digital_dataset).documents[0]
    with pytest.raises(LookupError):
        graph.start(upload.model_copy(update={"documents": (copies[0], other)}))
    stranger = tmp_path / "x.pdf"
    stranger.write_bytes(b"%PDF-1.4 not a claim")
    with pytest.raises(LookupError):
        graph.start(
            upload.model_copy(
                update={"documents": (DocumentRef(file_name="x.pdf", path=str(stranger)),)}
            )
        )


def test_demo_refuses_outside_local(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("JWT_SECRET", "x" * 40)
    assert demo.main([]) == 2
