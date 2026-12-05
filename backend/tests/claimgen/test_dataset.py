from __future__ import annotations

import hashlib
import json
from pathlib import Path

from claimgen.dataset import DISCLAIMER, GenerationConfig, generate, load_claims


def test_generate_writes_consistent_dataset(tmp_path: Path) -> None:
    manifest = generate(GenerationConfig(n=16, seed=5, scan_rate=0.5), tmp_path)
    assert manifest["n_claims"] == 16
    assert manifest["disclaimer"] == DISCLAIMER
    assert json.loads((tmp_path / "manifest.json").read_text()) == manifest

    claims = load_claims(tmp_path / "claims.jsonl")
    assert [c.claim_id for c in claims] == [f"CLM-2026-{i:05d}" for i in range(1, 17)]
    for c in claims:
        assert c.documents.claim_form.claim_number == c.claim_id
        assert len(c.rendered) == 3
        assert c.fields, "every claim has labelled fields"
        for doc in c.rendered:
            path = tmp_path / doc.file_path
            assert path.exists()
            assert hashlib.sha256(path.read_bytes()).hexdigest() == doc.sha256
            assert path.suffix == (".jpg" if doc.is_scanned else ".pdf")
        if c.label.duplicate_of:
            assert c.label.duplicate_of < c.claim_id


def test_labels_do_not_depend_on_rendering(tmp_path: Path) -> None:
    a = generate(GenerationConfig(n=12, seed=9, render=False), tmp_path / "a")
    b = generate(GenerationConfig(n=12, seed=9, render=True), tmp_path / "b")
    assert a["by_decision"] == b["by_decision"]
    la = [c.label for c in load_claims(tmp_path / "a" / "claims.jsonl")]
    lb = [c.label for c in load_claims(tmp_path / "b" / "claims.jsonl")]
    assert la == lb
