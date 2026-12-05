from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import numpy as np
import pytest

from claimgen.dataset import GenerationConfig, generate, load_claims
from claimpilot.domain import FraudPattern, SyntheticClaim
from claimpilot.evaluation.fraud import evaluate, featurize, main
from claimpilot.fraud import rules
from claimpilot.fraud.agent import FraudAgent, RiskBand
from claimpilot.fraud.features import FEATURES, FeatureRow, ReferenceStats, compute, explain
from claimpilot.fraud.model import FraudModel
from claimpilot.fraud.similarity import BillRecord, InMemoryClaimHistory, compare
from claimpilot.fraud.train import pick_thresholds, train


@pytest.fixture(scope="module")
def claims(label_dataset: Path) -> list[SyntheticClaim]:
    return load_claims(label_dataset / "claims.jsonl")


@pytest.fixture(scope="module")
def reference(claims: list[SyntheticClaim]) -> ReferenceStats:
    return ReferenceStats.fit(c.documents for c in claims if not c.label.is_fraud)


@pytest.fixture(scope="module")
def trained(tmp_path_factory: pytest.TempPathFactory, label_dataset: Path) -> tuple[Path, dict]:  # type: ignore[type-arg]
    """A small model trained end to end (400 claims), MLflow store in a temp dir."""
    root = tmp_path_factory.mktemp("fraud")
    train_dir = root / "train"
    generate(GenerationConfig(n=400, seed=99, render=False), train_dir)
    mp = pytest.MonkeyPatch()
    mp.chdir(root)
    try:
        test = train(train_dir, label_dataset, root / "model")
    finally:
        mp.undo()
    return root, test


@pytest.fixture(scope="module")
def model(trained: tuple[Path, dict]) -> FraudModel:  # type: ignore[type-arg]
    return FraudModel.load(trained[0] / "model")


def _by_scenario(claims: list[SyntheticClaim], scenario: str) -> SyntheticClaim:
    return next(c for c in claims if c.label.scenario == scenario)


# ------------------------------------------------------------------ features
def test_features_cover_every_name(claims: list[SyntheticClaim], reference: ReferenceStats) -> None:
    c = claims[0]
    row = compute(c.documents, c.policy, c.member_id, reference, [])
    assert list(row.values) == list(FEATURES)
    assert len(row.vector()) == len(FEATURES)
    assert all(isinstance(explain(f, row), str) and explain(f, row) for f in FEATURES)
    assert row.values["dup_similarity"] == 0.0


def test_inflated_bill_has_high_price_ratio(
    claims: list[SyntheticClaim], reference: ReferenceStats
) -> None:
    inflated = _by_scenario(claims, "fraud_inflated_bill")
    clean = _by_scenario(claims, "clean")
    r_inf = compute(inflated.documents, inflated.policy, inflated.member_id, reference, [])
    r_cln = compute(clean.documents, clean.policy, clean.member_id, reference, [])
    assert r_inf.values["unit_price_ratio_median"] > r_cln.values["unit_price_ratio_median"]
    assert 0.5 < r_cln.values["unit_price_ratio_median"] < 1.5


def test_reference_stats_round_trip(tmp_path: Path, reference: ReferenceStats) -> None:
    path = tmp_path / "ref.json"
    reference.save(path)
    assert ReferenceStats.load(path) == reference


# ------------------------------------------------------------------ similarity
def test_resubmitted_bill_is_found(claims: list[SyntheticClaim]) -> None:
    dup = next(c for c in claims if c.label.duplicate_of)
    original = next(c for c in claims if c.claim_id == dup.label.duplicate_of)
    old = BillRecord.of(original.claim_id, original.member_id, original.documents.hospital_bill)
    new = BillRecord.of(dup.claim_id, dup.member_id, dup.documents.hospital_bill)
    hit = compare(new, old)
    assert hit.line_overlap >= 0.8
    assert hit.different_member
    assert hit.similarity >= 0.6
    assert "bill lines identical" in hit.describe()

    history = InMemoryClaimHistory()
    for c in claims:
        if c.claim_id != dup.claim_id:
            history.add(BillRecord.of(c.claim_id, c.member_id, c.documents.hospital_bill))
    assert history.similar(new, 3)[0].claim_id == original.claim_id


def test_identical_bill_scores_one(claims: list[SyntheticClaim]) -> None:
    c = claims[0]
    rec = BillRecord.of(c.claim_id, c.member_id, c.documents.hospital_bill)
    same = compare(rec, rec)
    assert same.line_overlap == 1.0
    assert same.bill_number_match == "exact"
    assert not same.different_member


# ------------------------------------------------------------------ rules
def _row(**overrides: float) -> FeatureRow:
    values = dict.fromkeys(FEATURES, 0.0)
    values.update(
        {
            "days_since_inception": 400.0,
            "los_vs_typical": 1.0,
            "unit_price_ratio_median": 1.0,
            "los_nights": 3.0,
        }
    )
    values.update(overrides)
    return FeatureRow(values, typical_los=3.0, typical_bill=50_000.0)


def test_rule_flags() -> None:
    assert rules.flags(_row()) == []
    early = rules.flags(_row(days_since_inception=40))
    assert [f.pattern for f in early] == [FraudPattern.EARLY_POLICY_CLAIM]
    assert early[0].clause_id == "G2"
    assert rules.flags(_row(days_since_inception=40, is_accident=1.0)) == []
    assert rules.flags(_row(los_vs_typical=2.0))[0].clause_id == "G8"
    assert rules.flags(_row(unit_price_ratio_median=2.5))[0].pattern is FraudPattern.INFLATED_BILL
    assert rules.flags(_row(dup_line_overlap=0.9)) == []  # no different-member match
    dup = rules.flags(_row(dup_line_overlap=0.9), duplicate_of="CLM-1")
    assert dup[0].pattern is FraudPattern.DUPLICATE_BILL and "CLM-1" in dup[0].detail


# ------------------------------------------------------------------ thresholds
def test_pick_thresholds_orders_bands() -> None:
    rng = np.random.default_rng(0)
    y = np.array([0] * 200 + [1] * 40)
    scores = np.concatenate([rng.uniform(0, 0.6, 200), rng.uniform(0.4, 1.0, 40)])
    review, high = pick_thresholds(y, scores)
    assert 0 < review <= high <= 1
    assert (scores[y == 1] >= review).mean() >= 0.98


# ------------------------------------------------------------------ model
def test_training_produces_a_useful_model(trained: tuple[Path, dict]) -> None:  # type: ignore[type-arg]
    root, test = trained
    assert {"model.json", "reference.json", "meta.json"} <= {
        p.name for p in (root / "model").iterdir()
    }
    assert (root / "mlflow.db").is_file()
    assert test["pr_auc"] > 0.7
    assert test["fraud"] > 0


def test_shap_contributions_add_up_to_the_score(
    model: FraudModel, claims: list[SyntheticClaim]
) -> None:
    c = claims[0]
    row = compute(c.documents, c.policy, c.member_id, model.reference, [])
    contrib = model.contributions(row)
    assert set(contrib) == set(FEATURES)
    margin = float(model.booster.predict(model._matrix([row]), output_margin=True)[0])
    bias = float(model.booster.predict(model._matrix([row]), pred_contribs=True)[0][-1])
    assert sum(contrib.values()) + bias == pytest.approx(margin, abs=1e-4)
    assert float(model.predict([row])[0]) == pytest.approx(1 / (1 + np.exp(-margin)), abs=1e-5)


def test_model_rejects_mismatched_features(trained: tuple[Path, dict], tmp_path: Path) -> None:  # type: ignore[type-arg]
    src = trained[0] / "model"
    for name in ("model.json", "reference.json"):
        (tmp_path / name).write_bytes((src / name).read_bytes())
    meta = json.loads((src / "meta.json").read_text())
    meta["features"] = meta["features"][:-1]
    (tmp_path / "meta.json").write_text(json.dumps(meta))
    with pytest.raises(ValueError, match="feature"):
        FraudModel.load(tmp_path)


# ------------------------------------------------------------------ agent
def test_agent_explains_and_routes(model: FraudModel, claims: list[SyntheticClaim]) -> None:
    agent = FraudAgent(model)
    results = {
        c.claim_id: agent.assess(c.claim_id, c.documents, c.policy, c.member_id)
        for c in sorted(claims, key=lambda c: c.claim_id)
    }
    for c in claims:
        a = results[c.claim_id]
        assert a.band in RiskBand
        assert all(f.shap > 0 for f in a.factors)
        assert all(f.shap < 0 for f in a.mitigating)
        if a.needs_investigation:
            assert "G2" in a.cited_clauses
    flagged = [results[c.claim_id] for c in claims if c.label.is_fraud]
    caught = sum(a.needs_investigation for a in flagged)
    assert caught / len(flagged) >= 0.6
    dup = next(c for c in claims if c.label.duplicate_of)
    assert results[dup.claim_id].similar_claims[0].claim_id == dup.label.duplicate_of
    assert any(f.pattern is FraudPattern.DUPLICATE_BILL for f in results[dup.claim_id].flags)


def test_agent_bands_follow_thresholds(model: FraudModel, claims: list[SyntheticClaim]) -> None:
    c = _by_scenario(claims, "clean")
    a = FraudAgent(model).assess(c.claim_id, c.documents, c.policy, c.member_id, remember=False)
    expected = (
        RiskBand.HIGH
        if a.score >= model.high_threshold
        else RiskBand.REVIEW
        if a.score >= model.threshold
        else RiskBand.LOW
    )
    assert a.band is expected


def test_remember_false_keeps_history_clean(
    model: FraudModel, claims: list[SyntheticClaim]
) -> None:
    agent = FraudAgent(model)
    c = claims[0]
    agent.assess(c.claim_id, c.documents, c.policy, c.member_id, remember=False)
    again = agent.assess(c.claim_id, c.documents, c.policy, c.member_id)
    assert again.similar_claims == ()


def test_early_policy_claim_gets_flag(model: FraudModel, claims: list[SyntheticClaim]) -> None:
    c = _by_scenario(claims, "clean")
    early = c.policy.model_copy(
        update={"inception_date": c.documents.claim_form.admission_date - timedelta(days=45)}
    )
    a = FraudAgent(model).assess(c.claim_id, c.documents, early, c.member_id)
    if not c.documents.claim_form.is_accident:
        assert any(f.pattern is FraudPattern.EARLY_POLICY_CLAIM for f in a.flags)


# ------------------------------------------------------------------ evaluation
def test_evaluate_reports_model_and_rules(model: FraudModel, claims: list[SyntheticClaim]) -> None:
    m = evaluate(model, featurize(claims, model.reference))
    assert m["claims"] == len(claims)
    for key in (
        "pr_auc",
        "precision_at_review",
        "recall_at_review",
        "rules_recall",
        "false_alarm_rate",
    ):
        assert 0 <= m[key] <= 1
    assert set(m["recall_by_pattern"]) <= {p.value for p in FraudPattern}


def test_eval_cli(trained: tuple[Path, dict], label_dataset: Path, tmp_path: Path) -> None:  # type: ignore[type-arg]
    out = tmp_path / "reports"
    code = main(
        [
            "--data-dir",
            str(label_dataset),
            "--model-dir",
            str(trained[0] / "model"),
            "--out-dir",
            str(out),
        ]
    )
    assert code == 0
    assert "PR-AUC" in (out / "fraud.md").read_text()
    assert json.loads((out / "fraud.json").read_text())["claims"] == 60
    assert main(["--data-dir", str(tmp_path / "missing")]) == 2


def test_remembered_bill_is_found_as_duplicate(
    model: FraudModel, claims: list[SyntheticClaim]
) -> None:
    dup = next(c for c in claims if c.label.duplicate_of)
    original = next(c for c in claims if c.claim_id == dup.label.duplicate_of)
    agent = FraudAgent(model)
    agent.remember(original.claim_id, original.member_id, original.documents.hospital_bill)
    a = agent.assess(dup.claim_id, dup.documents, dup.policy, dup.member_id)
    assert a.similar_claims[0].claim_id == original.claim_id
    assert any(f.pattern is FraudPattern.DUPLICATE_BILL for f in a.flags)
