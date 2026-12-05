"""Fraud model evaluation on a labelled claim set.

    uv run python -m claimpilot.evaluation.fraud          # scores data/synthetic

Reports PR-AUC (the headline metric when fraud is rare), ROC-AUC, precision and
recall at the review threshold, recall per fraud pattern, the false-alarm rate
on legitimate claims, and the same numbers for the rule flags alone, so the
model's added value is visible.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from sklearn.metrics import average_precision_score, roc_auc_score

from claimpilot.domain import SyntheticClaim
from claimpilot.evaluation.extraction import load_claims
from claimpilot.fraud import rules
from claimpilot.fraud.features import FeatureRow, ReferenceStats, compute
from claimpilot.fraud.model import DEFAULT_MODEL_DIR, FraudModel
from claimpilot.fraud.similarity import BillRecord, InMemoryClaimHistory


@dataclass
class Featurized:
    claims: list[SyntheticClaim]
    rows: list[FeatureRow]
    labels: np.ndarray
    rule_hit: np.ndarray


def featurize(claims: list[SyntheticClaim], ref: ReferenceStats) -> Featurized:
    """Features in submission order, each claim compared only with earlier ones."""
    history = InMemoryClaimHistory()
    rows, hits = [], []
    for c in sorted(claims, key=lambda c: c.claim_id):
        record = BillRecord.of(c.claim_id, c.member_id, c.documents.hospital_bill)
        similar = history.similar(record, 3)
        row = compute(c.documents, c.policy, c.member_id, ref, similar)
        top = similar[0] if similar else None
        hits.append(bool(rules.flags(row, top.claim_id if top and top.different_member else None)))
        rows.append(row)
        history.add(record)
    ordered = sorted(claims, key=lambda c: c.claim_id)
    return Featurized(
        ordered,
        rows,
        np.array([c.label.is_fraud for c in ordered], dtype=int),
        np.array(hits, dtype=bool),
    )


def _pr(pred: np.ndarray, y: np.ndarray) -> tuple[float, float]:
    tp = int((pred & (y == 1)).sum())
    precision = tp / int(pred.sum()) if pred.sum() else 0.0
    recall = tp / int(y.sum()) if y.sum() else 0.0
    return round(precision, 4), round(recall, 4)


def evaluate(model: FraudModel, data: Featurized) -> dict[str, Any]:
    scores = model.predict(data.rows)
    y = data.labels
    review = scores >= model.threshold
    high = scores >= model.high_threshold
    per_pattern: dict[str, Counter[str]] = defaultdict(Counter)
    per_scenario: dict[str, list[float]] = defaultdict(list)
    for c, s, r, h in zip(data.claims, scores, review, data.rule_hit, strict=True):
        per_scenario[c.label.scenario].append(float(s))
        for p in c.label.fraud_patterns:
            per_pattern[p.value]["n"] += 1
            per_pattern[p.value]["model"] += int(r)
            per_pattern[p.value]["rules"] += int(h)
    legit = y == 0
    p_review, r_review = _pr(review, y)
    p_high, r_high = _pr(high, y)
    p_rules, r_rules = _pr(data.rule_hit, y)
    return {
        "claims": len(y),
        "fraud": int(y.sum()),
        "pr_auc": round(float(average_precision_score(y, scores)), 4),
        "roc_auc": round(float(roc_auc_score(y, scores)), 4),
        "review_threshold": model.threshold,
        "high_threshold": model.high_threshold,
        "precision_at_review": p_review,
        "recall_at_review": r_review,
        "precision_at_high": p_high,
        "recall_at_high": r_high,
        "false_alarm_rate": round(float(review[legit].mean()), 4) if legit.any() else 0.0,
        "rules_precision": p_rules,
        "rules_recall": r_rules,
        "rules_false_alarm_rate": round(float(data.rule_hit[legit].mean()), 4),
        "recall_by_pattern": {
            k: {
                "n": v["n"],
                "model": round(v["model"] / v["n"], 4),
                "rules": round(v["rules"] / v["n"], 4),
            }
            for k, v in sorted(per_pattern.items())
        },
        "mean_score_by_scenario": {
            k: round(float(np.mean(v)), 4) for k, v in sorted(per_scenario.items())
        },
    }


def to_markdown(m: dict[str, Any], title: str) -> str:
    def pct(x: float) -> str:
        return f"{x:.1%}"

    lines = [
        f"# {title}",
        "",
        f"{m['claims']} claims, {m['fraud']} fraud.",
        "",
        "| Metric | Model | Rule flags only |",
        "|---|---|---|",
        f"| PR-AUC | {m['pr_auc']:.3f} | - |",
        f"| ROC-AUC | {m['roc_auc']:.3f} | - |",
        f"| Precision (sent for review) | {pct(m['precision_at_review'])} | "
        f"{pct(m['rules_precision'])} |",
        f"| Recall (fraud caught) | {pct(m['recall_at_review'])} | {pct(m['rules_recall'])} |",
        f"| False alarms on legitimate claims | {pct(m['false_alarm_rate'])} | "
        f"{pct(m['rules_false_alarm_rate'])} |",
        f"| Precision / recall at high-risk threshold | {pct(m['precision_at_high'])} / "
        f"{pct(m['recall_at_high'])} | - |",
        "",
        f"Review threshold {m['review_threshold']:.3f}, high-risk threshold "
        f"{m['high_threshold']:.3f}.",
        "",
        "## Recall by fraud pattern",
        "",
        "| Pattern | Claims | Model | Rules |",
        "|---|---|---|---|",
        *[
            f"| {k} | {v['n']} | {pct(v['model'])} | {pct(v['rules'])} |"
            for k, v in m["recall_by_pattern"].items()
        ],
        "",
        "## Mean score by scenario",
        "",
        *[f"- {k}: {v:.3f}" for k, v in m["mean_score_by_scenario"].items()],
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path("data/synthetic"))
    parser.add_argument("--model-dir", type=Path, default=DEFAULT_MODEL_DIR)
    parser.add_argument("--out-dir", type=Path, default=Path("eval/reports"))
    args = parser.parse_args(argv)
    if not (args.data_dir / "claims.jsonl").is_file():
        sys.stderr.write(f"No dataset at {args.data_dir}. Run `make generate` first.\n")
        return 2
    model = FraudModel.load(args.model_dir)
    metrics = evaluate(model, featurize(load_claims(args.data_dir), model.reference))
    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "fraud.json").write_text(json.dumps(metrics, indent=2) + "\n")
    md = to_markdown(metrics, f"Fraud model {model.version} on {args.data_dir}")
    (args.out_dir / "fraud.md").write_text(md)
    sys.stdout.write(md + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
