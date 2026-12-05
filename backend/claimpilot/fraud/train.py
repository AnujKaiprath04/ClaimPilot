"""Train the fraud model and log the run to MLflow.

    uv run python -m claimpilot.fraud.train

Data: a 4,000-claim training set from its own generator seed (`data/train`,
created if missing) and, as the untouched test set, the 300-claim dataset in
`data/synthetic`. Within the training set, 20% (stratified) is held out to
early-stop the trees and pick thresholds, so the test set is used once, for the
reported numbers.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
import xgboost as xgb
from sklearn.metrics import average_precision_score, precision_recall_curve
from sklearn.model_selection import train_test_split

from claimgen.dataset import GenerationConfig, generate
from claimpilot.evaluation.extraction import load_claims
from claimpilot.evaluation.fraud import Featurized, evaluate, featurize, to_markdown
from claimpilot.fraud.features import FEATURES, ReferenceStats
from claimpilot.fraud.model import DEFAULT_MODEL_DIR, FraudModel

VERSION = "fraud-xgb-v1"
TRAIN_SEED = 2024
TRAIN_N = 4000
REVIEW_RECALL = 0.98
HIGH_PRECISION = 0.99
PARAMS: dict[str, Any] = {
    "objective": "binary:logistic",
    "eval_metric": "aucpr",
    "max_depth": 3,
    "eta": 0.05,
    "subsample": 0.8,
    "colsample_bytree": 0.8,
    "min_child_weight": 2,
    "lambda": 1.0,
    "seed": 7,
    "nthread": 1,
}


def pick_thresholds(y: np.ndarray, scores: np.ndarray) -> tuple[float, float]:
    """Review: the highest threshold that still catches REVIEW_RECALL of fraud.
    High risk: the lowest threshold whose precision reaches HIGH_PRECISION."""
    precision, recall, thresholds = precision_recall_curve(y, scores)
    ok = np.where(recall[:-1] >= REVIEW_RECALL)[0]
    review = float(thresholds[ok[-1]]) if len(ok) else 0.5
    good = np.where(precision[:-1] >= HIGH_PRECISION)[0]
    high = float(thresholds[good[0]]) if len(good) else 0.9
    return round(review, 4), round(max(high, review), 4)


def _matrix(data: Featurized, idx: np.ndarray) -> xgb.DMatrix:
    x = np.asarray([data.rows[i].vector() for i in idx], dtype=np.float32)
    return xgb.DMatrix(x, label=data.labels[idx], feature_names=list(FEATURES))


def train(train_dir: Path, test_dir: Path, out_dir: Path) -> dict[str, Any]:
    if not (train_dir / "claims.jsonl").is_file():
        generate(GenerationConfig(n=TRAIN_N, seed=TRAIN_SEED, render=False), train_dir)
    train_claims = load_claims(train_dir)
    idx = np.arange(len(train_claims))
    labels = np.array([c.label.is_fraud for c in sorted(train_claims, key=lambda c: c.claim_id)])
    fit_idx, val_idx = train_test_split(idx, test_size=0.2, stratify=labels, random_state=7)

    ordered = sorted(train_claims, key=lambda c: c.claim_id)
    fit_set = set(fit_idx.tolist())
    ref = ReferenceStats.fit(
        c.documents for i, c in enumerate(ordered) if i in fit_set and not c.label.is_fraud
    )
    data = featurize(train_claims, ref)

    dfit, dval = _matrix(data, fit_idx), _matrix(data, val_idx)
    pos = float(data.labels[fit_idx].sum())
    params = {**PARAMS, "scale_pos_weight": (len(fit_idx) - pos) / pos}
    booster = xgb.train(
        params,
        dfit,
        num_boost_round=600,
        evals=[(dval, "val")],
        early_stopping_rounds=40,
        verbose_eval=False,
    )
    booster = booster[: booster.best_iteration + 1]
    val_scores = booster.predict(dval)
    review, high = pick_thresholds(data.labels[val_idx], val_scores)

    model = FraudModel(
        booster,
        ref,
        review,
        high,
        VERSION,
        {
            "train_seed": TRAIN_SEED,
            "train_claims": len(train_claims),
            "trees": booster.num_boosted_rounds(),
            "val_pr_auc": round(
                float(average_precision_score(data.labels[val_idx], val_scores)), 4
            ),
            "params": params,
        },
    )
    test = evaluate(model, featurize(load_claims(test_dir), ref))
    model.meta["test"] = {
        k: test[k]
        for k in (
            "pr_auc",
            "roc_auc",
            "precision_at_review",
            "recall_at_review",
            "false_alarm_rate",
        )
    }
    model.save(out_dir)
    importance = booster.get_score(importance_type="gain")
    _log_mlflow(model, test, importance, out_dir)
    return test


def _log_mlflow(
    model: FraudModel, test: dict[str, Any], importance: dict[str, Any], out_dir: Path
) -> None:
    try:
        import mlflow  # noqa: PLC0415 - optional: the `ml` dependency group
    except ImportError:
        sys.stderr.write("mlflow not installed; skipping experiment tracking\n")
        return
    mlflow.set_tracking_uri("sqlite:///mlflow.db")
    mlflow.set_experiment("claimpilot-fraud")
    with mlflow.start_run(run_name=model.version):
        mlflow.log_params(model.meta["params"])
        mlflow.log_params(
            {
                "train_seed": TRAIN_SEED,
                "train_claims": TRAIN_N,
                "trees": model.meta["trees"],
                "features": len(FEATURES),
            }
        )
        mlflow.log_metrics(
            {
                "val_pr_auc": model.meta["val_pr_auc"],
                "review_threshold": model.threshold,
                "high_threshold": model.high_threshold,
                **{f"test_{k}": v for k, v in test.items() if isinstance(v, int | float)},
            }
        )
        mlflow.log_dict(importance, "feature_importance_gain.json")
        mlflow.log_artifacts(str(out_dir), artifact_path="model")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--train-dir", type=Path, default=Path("data/train"))
    parser.add_argument("--test-dir", type=Path, default=Path("data/synthetic"))
    parser.add_argument("--model-dir", type=Path, default=DEFAULT_MODEL_DIR)
    parser.add_argument("--report-dir", type=Path, default=Path("eval/reports"))
    args = parser.parse_args(argv)
    if not (args.test_dir / "claims.jsonl").is_file():
        sys.stderr.write(f"No test dataset at {args.test_dir}. Run `make generate` first.\n")
        return 2
    test = train(args.train_dir, args.test_dir, args.model_dir)
    md = to_markdown(test, f"Fraud model {VERSION}: test set {args.test_dir}")
    args.report_dir.mkdir(parents=True, exist_ok=True)
    (args.report_dir / "fraud.md").write_text(md)
    (args.report_dir / "fraud.json").write_text(json.dumps(test, indent=2) + "\n")
    sys.stdout.write(md + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
