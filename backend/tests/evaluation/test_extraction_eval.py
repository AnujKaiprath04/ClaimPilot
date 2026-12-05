from __future__ import annotations

import json
from pathlib import Path

import pytest

from claimpilot.evaluation.extraction import main, values_equal


def test_values_equal() -> None:
    assert values_equal("87270.00", "87270")
    assert values_equal("Marina  Crest", "marina crest")
    assert not values_equal("2025-06-12", "2025-06-13")
    assert not values_equal("x", None)


def test_oracle_eval_writes_reports(digital_dataset: Path, tmp_path: Path) -> None:
    assert (
        main(
            ["--n", "3", "--oracle", "--data-dir", str(digital_dataset), "--out-dir", str(tmp_path)]
        )
        == 0
    )
    summary = json.loads((tmp_path / "extraction-oracle-n3.json").read_text())
    assert summary["field_accuracy"]["rate"] == 1.0
    assert summary["bbox_iou_at_0_5"]["rate"] >= 0.99
    assert summary["classification"]["rate"] == 1.0
    assert "Field accuracy" in (tmp_path / "extraction-oracle-n3.md").read_text()


def test_live_eval_needs_keys(
    digital_dataset: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)  # no .env here
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    assert main(["--n", "1", "--data-dir", str(digital_dataset)]) == 2
    assert main(["--n", "1", "--data-dir", str(tmp_path / "nope")]) == 2
