"""The eval gate: thresholds, baseline regressions, and the committed config."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from claimpilot.evaluation import gate
from claimpilot.evaluation.gate import Check, evaluate

ROOT = Path(__file__).resolve().parents[3]


def test_floor_ceiling_and_regression() -> None:
    acc = Check(metric="a.rate", label="acc", min=0.9, tolerance=0.02)
    assert evaluate(acc, {"a": {"rate": 0.95}}, {"a": {"rate": 0.96}}).status == "pass"
    assert evaluate(acc, {"a": {"rate": 0.85}}, None).status == "fail"
    regressed = evaluate(acc, {"a": {"rate": 0.92}}, {"a": {"rate": 0.96}})
    assert regressed.status == "regressed" and "worse than the baseline" in regressed.note
    # Getting better than the baseline is never a regression.
    assert evaluate(acc, {"a": {"rate": 0.99}}, {"a": {"rate": 0.91}}).status == "pass"

    cost = Check(metric="cost", label="cost", max=1.0, tolerance=0.1)
    assert evaluate(cost, {"cost": "0.50"}, {"cost": "0.45"}).status == "pass"  # decimal strings
    assert evaluate(cost, {"cost": "0.70"}, {"cost": "0.45"}).status == "regressed"
    assert evaluate(cost, {"cost": 1.2}, None).status == "fail"


def test_missing_metric_and_sums() -> None:
    failures = Check(metric="failed", label="failed", max=0, aggregate="sum")
    assert evaluate(failures, {"failed": {}}, None).status == "pass"
    assert evaluate(failures, {"failed": {"extract": 1, "policy": 2}}, None).value == 3
    assert evaluate(failures, {}, None).status == "missing"
    assert evaluate(failures, None, None).status == "missing"


def test_a_check_needs_one_limit() -> None:
    with pytest.raises(ValueError):
        Check(metric="x", label="x")
    with pytest.raises(ValueError):
        Check(metric="x", label="x", min=1, max=2)


@pytest.mark.parametrize("profile", ["offline", "live"])
def test_committed_config_parses(profile: str) -> None:
    p = gate.load_profile(ROOT / "eval/gate.toml", profile)
    assert p.suites and all(s.checks for s in p.suites)
    assert any(
        c.metric == "fraud_paid_automatically" and c.max == 0 for s in p.suites for c in s.checks
    )


def test_the_offline_baseline_passes_its_own_gate(tmp_path: Path) -> None:
    """Every offline check names a metric the committed baseline has, and the baseline passes."""
    profile = gate.load_profile(ROOT / "eval/gate.toml", "offline")
    base = ROOT / "eval/baseline"
    result = gate.check_profile(profile, base, base)
    bad = [
        (s.name, c.label, c.status) for s in result.suites for c in s.checks if c.status != "pass"
    ]
    assert bad == []
    stem = gate.write(result, tmp_path)
    assert json.loads(stem.with_suffix(".json").read_text())["passed"] is True
    assert "Eval gate passed" in stem.with_suffix(".md").read_text()


def test_failing_gate_exits_1(tmp_path: Path) -> None:
    reports, base = tmp_path / "reports", tmp_path / "base"
    for d in (reports, base):
        d.mkdir()
    (base / "fraud.json").write_text(json.dumps({"pr_auc": 0.99}))
    (reports / "fraud.json").write_text(json.dumps({"pr_auc": 0.96}))
    config = tmp_path / "gate.toml"
    config.write_text(
        '[profiles.t]\n[[profiles.t.suites]]\nname = "fraud"\nmodule = "m"\nargs = []\n'
        'report = "fraud"\nchecks = [{ metric = "pr_auc", min = 0.95, tolerance = 0.02,'
        ' label = "PR-AUC" }]\n'
    )
    argv = ["check", "--profile", "t", "--config", str(config)]
    argv += ["--reports-dir", str(reports), "--baseline-dir", str(base)]
    assert gate.main(argv) == 1
    assert "📉" in (reports / "gate-t.md").read_text()
