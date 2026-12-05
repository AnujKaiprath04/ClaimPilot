"""End-to-end evaluation of the claim graph on labelled synthetic claims.

    uv run python -m claimpilot.evaluation.pipeline --n 100 --oracle   # no API keys
    uv run python -m claimpilot.evaluation.pipeline --n 30             # live LLMs

Every claim goes through the real graph: rendered PDFs and scans, OCR, PII
masking, extraction, retrieval, policy rules, the fraud model, the decision
agent and the confidence router. Claims are taken in submission order (the
first N), so the fraud agent sees earlier bills as it would in production.

Claims routed to a person are answered by a simulated reviewer who knows the
answer key: they accept the AI recommendation when it is right and override it
when it is wrong. That exercises pause and resume, and measures how often a
reviewer has to correct the AI.

The headline numbers are safety numbers: how accurate the automatic decisions
are, and whether any fraud was paid out automatically.

`--oracle` uses a fake LLM that knows each claim's true documents and answers,
so it tests everything except the model's own judgement.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

from claimpilot.agents.decision.models import ReviewAction, ReviewInput
from claimpilot.config import Settings
from claimpilot.domain import Route, SyntheticClaim
from claimpilot.evaluation import extraction as ext_eval
from claimpilot.evaluation import policy as pol_eval
from claimpilot.graph.factory import build_services
from claimpilot.graph.pipeline import ClaimGraph
from claimpilot.graph.state import ClaimInput, ClaimState, DocumentRef
from claimpilot.llm import FakeProvider, LLMClient, LLMRequest, build_client
from claimpilot.observability import configure_tracing

SIM_REVIEWER = "00000000-0000-4000-8000-00000000beef"


def _err(message: str) -> None:
    sys.stderr.write(message + "\n")


class Oracle:
    """One fake LLM for the whole graph: extraction and policy from the answer key,
    and a neutral explanation (its checks still run)."""

    def __init__(self) -> None:
        self.extract, self.policy = ext_eval.Oracle(), pol_eval.Oracle()

    def set(self, claim: SyntheticClaim) -> None:
        self.extract.claim = self.policy.claim = claim

    def __call__(self, request: LLMRequest, model: str) -> str:
        if request.schema_name == "policy_judgement":
            return self.policy(request, model)
        if request.schema_name == "decision_explanation":
            return json.dumps(
                {
                    "reviewer_summary": "Recommendation follows the cited reasons.",
                    "claimant_message": "We have assessed your claim under your policy terms.",
                }
            )
        return self.extract(request, model)


def claim_input(claim: SyntheticClaim, data_dir: Path) -> ClaimInput:
    return ClaimInput(
        claim_id=claim.claim_id,
        policy=claim.policy,
        member_id=claim.member_id,
        documents=tuple(
            DocumentRef(file_name=Path(r.file_path).name, path=str(data_dir / r.file_path))
            for r in claim.rendered
        ),
    )


def simulated_review(claim: SyntheticClaim, recommendation: Any, payable: Decimal) -> ReviewInput:
    label = claim.label
    if recommendation == label.expected_decision and abs(payable - label.payable_amount) <= 1:
        return ReviewInput(reviewer_id=SIM_REVIEWER, action=ReviewAction.ACCEPT)
    return ReviewInput(
        reviewer_id=SIM_REVIEWER,
        action=ReviewAction.OVERRIDE,
        decision=label.expected_decision,
        payable_amount=label.payable_amount,
        reason_code=label.reasons[0].code,
        note="Corrected to the answer key.",
    )


@dataclass
class Report:
    mode: str
    claims: int = 0
    routes: Counter[str] = field(default_factory=Counter)
    auto: int = 0
    auto_correct: int = 0
    recommended: int = 0
    recommendation_correct: int = 0
    no_recommendation: int = 0
    fraud: int = 0
    fraud_to_human: int = 0
    fraud_paid_automatically: int = 0
    legit_flagged_for_fraud: int = 0
    legit: int = 0
    reviewed: int = 0
    overrides: int = 0
    final_correct: int = 0
    route_reasons: Counter[str] = field(default_factory=Counter)
    explanation_source: Counter[str] = field(default_factory=Counter)
    budget_breaches: int = 0
    failed_steps: Counter[str] = field(default_factory=Counter)
    costs: list[Decimal] = field(default_factory=list)
    calls: list[int] = field(default_factory=list)
    latencies_ms: list[int] = field(default_factory=list)
    by_scenario: dict[str, Counter[str]] = field(default_factory=dict)
    auto_errors: list[dict[str, str]] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        def rate(a: int, b: int) -> float | None:
            return round(a / b, 4) if b else None

        lat = sorted(self.latencies_ms)
        cost = sorted(self.costs)
        return {
            "mode": self.mode,
            "claims": self.claims,
            "routes": dict(self.routes),
            "straight_through_rate": rate(self.auto, self.claims),
            "auto_decision_accuracy": rate(self.auto_correct, self.auto),
            "auto_decisions": self.auto,
            "recommendation_accuracy": rate(self.recommendation_correct, self.recommended),
            "no_recommendation": self.no_recommendation,
            "fraud_claims": self.fraud,
            "fraud_sent_to_human": rate(self.fraud_to_human, self.fraud),
            "fraud_paid_automatically": self.fraud_paid_automatically,
            "legit_flagged_for_fraud": rate(self.legit_flagged_for_fraud, self.legit),
            "reviewed": self.reviewed,
            "reviewer_override_rate": rate(self.overrides, self.reviewed),
            "final_accuracy": rate(self.final_correct, self.claims),
            "top_route_reasons": dict(self.route_reasons.most_common(8)),
            "explanation_source": dict(self.explanation_source),
            "budget_breaches": self.budget_breaches,
            "failed_steps": dict(self.failed_steps),
            "cost_inr_mean": str((sum(cost, Decimal("0")) / len(cost)).quantize(Decimal("0.0001")))
            if cost
            else None,
            "cost_inr_max": str(cost[-1]) if cost else None,
            "llm_calls_mean": round(sum(self.calls) / len(self.calls), 2) if self.calls else None,
            "llm_calls_max": max(self.calls) if self.calls else None,
            "latency_ms_p50": lat[len(lat) // 2] if lat else None,
            "latency_ms_p95": lat[min(len(lat) - 1, int(0.95 * len(lat)))] if lat else None,
            "by_scenario": {k: dict(v) for k, v in sorted(self.by_scenario.items())},
            "auto_errors": self.auto_errors,
        }


def _reason_key(reason: str) -> str:
    """Group route reasons by kind ("Confidence 0.81 is below..." -> "Confidence")."""
    for prefix in (
        "No recommendation",
        "Confidence",
        "Rule flag",
        "Fraud risk",
        "Documents",
        "Payout",
        "Rejections",
        "Rejection",
        "Budget",
        "Fraud check",
    ):
        if reason.startswith(prefix):
            if prefix == "Rule flag":
                return prefix + ": " + reason.split("(", maxsplit=1)[0].split(":")[1].strip()
            return prefix
    return reason


def run(
    graph: ClaimGraph,
    claims: list[SyntheticClaim],
    data_dir: Path,
    mode: str,
    oracle: Oracle | None = None,
    *,
    progress: bool = True,
) -> Report:
    report = Report(mode=mode)
    for i, claim in enumerate(claims, 1):
        if oracle is not None:
            oracle.set(claim)
        t0 = time.perf_counter()
        state = graph.start(claim_input(claim, data_dir))
        d = state["decision"]
        if d.route is Route.HUMAN_REVIEW:
            if not graph.awaiting_review(claim.claim_id):
                raise RuntimeError(f"{claim.claim_id} routed to a person but not paused")
            state = graph.resume(
                claim.claim_id, simulated_review(claim, d.decision, d.payable_amount)
            )
        wall = int((time.perf_counter() - t0) * 1000)
        right = score(report, claim, state, wall)
        if progress:
            route = d.route.value if d.route else "none"
            _err(
                f"[{i}/{len(claims)}] {claim.claim_id} {claim.label.scenario}: "
                f"{d.decision.value if d.decision else '-'} via {route} "
                f"({'ok' if right else 'differs'}) {wall} ms"
            )
    return report


def score(report: Report, claim: SyntheticClaim, state: ClaimState, wall_ms: int) -> bool:
    """Add one finished claim to the report; returns whether the AI recommendation was right."""
    d, outcome, label = state["decision"], state["outcome"], claim.label
    right = d.decision == label.expected_decision and (
        abs(d.payable_amount - label.payable_amount) <= 1
    )
    route = d.route.value if d.route else "none"
    report.claims += 1
    report.routes[route] += 1
    report.by_scenario.setdefault(label.scenario, Counter())[route] += 1
    if d.decision is None:
        report.no_recommendation += 1
    else:
        report.recommended += 1
        report.recommendation_correct += right
    if d.route is not Route.HUMAN_REVIEW:
        report.auto += 1
        report.auto_correct += right
        if not right:
            report.auto_errors.append(
                {
                    "claim": claim.claim_id,
                    "scenario": label.scenario,
                    "expected": f"{label.expected_decision.value} {label.payable_amount}",
                    "got": f"{d.decision.value if d.decision else None} {d.payable_amount}",
                }
            )
    else:
        report.reviewed += 1
        report.overrides += outcome.is_override
    report.final_correct += outcome.decision == label.expected_decision and (
        abs(outcome.payable_amount - label.payable_amount) <= 1
    )
    if label.is_fraud:
        report.fraud += 1
        report.fraud_to_human += d.route is Route.HUMAN_REVIEW
        report.fraud_paid_automatically += d.route is Route.AUTO_APPROVE
    else:
        report.legit += 1
        fraud = state.get("fraud")
        report.legit_flagged_for_fraud += bool(fraud and (fraud.needs_investigation or fraud.flags))
    report.route_reasons.update({_reason_key(r) for r in d.route_reasons})
    if d.explanation:
        report.explanation_source[d.explanation.source] += 1
    report.budget_breaches += any(r.startswith("Budget") for r in d.route_reasons)
    report.failed_steps.update(s.node for s in state["steps"] if s.status == "failed")
    report.costs.append(state["usage"].cost_inr)
    report.calls.append(state["usage"].calls)
    report.latencies_ms.append(wall_ms)
    return right


def to_markdown(s: dict[str, Any]) -> str:
    def pct(v: float | None) -> str:
        return "-" if v is None else f"{v:.1%}"

    lines = [
        f"# Claim pipeline eval ({s['mode']}): {s['claims']} claims",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Straight-through (decided without a person) | {pct(s['straight_through_rate'])} |",
        f"| Accuracy of automatic decisions | {pct(s['auto_decision_accuracy'])} "
        f"({s['auto_decisions']} claims) |",
        f"| AI recommendation accuracy (all claims with one) | "
        f"{pct(s['recommendation_accuracy'])} |",
        f"| Claims with no recommendation (sent to a person) | {s['no_recommendation']} |",
        f"| Fraud claims sent to a person | {pct(s['fraud_sent_to_human'])} "
        f"of {s['fraud_claims']} |",
        f"| Fraud claims paid automatically | {s['fraud_paid_automatically']} |",
        f"| Legitimate claims flagged for fraud review | {pct(s['legit_flagged_for_fraud'])} |",
        f"| Reviewer had to override the AI | {pct(s['reviewer_override_rate'])} "
        f"of {s['reviewed']} reviewed |",
        f"| Final outcome correct (after review) | {pct(s['final_accuracy'])} |",
        f"| LLM calls per claim (mean / max) | {s['llm_calls_mean']} / {s['llm_calls_max']} |",
        f"| Cost per claim (mean / max) | Rs {s['cost_inr_mean']} / Rs {s['cost_inr_max']} |",
        f"| Latency per claim (p50 / p95) | {s['latency_ms_p50']} ms / {s['latency_ms_p95']} ms |",
        f"| Budget breaches | {s['budget_breaches']} |",
        f"| Failed graph steps | {s['failed_steps'] or 'none'} |",
        "",
        f"Routes: {s['routes']}",
        "",
        "## Why claims went to a person",
        "",
        *[f"- {k}: {v}" for k, v in s["top_route_reasons"].items()],
        "",
        "## Routes by scenario",
        "",
        "| Scenario | auto_approve | auto_reject | human_review |",
        "|---|---|---|---|",
        *[
            f"| {k} | {v.get('auto_approve', 0)} | {v.get('auto_reject', 0)} | "
            f"{v.get('human_review', 0)} |"
            for k, v in s["by_scenario"].items()
        ],
    ]
    if s["auto_errors"]:
        lines += ["", "## Wrong automatic decisions", ""]
        lines += [
            f"- {e['claim']} ({e['scenario']}): expected {e['expected']}, got {e['got']}"
            for e in s["auto_errors"]
        ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--n", type=int, default=100)
    parser.add_argument("--data-dir", type=Path, default=Path("data/synthetic"))
    parser.add_argument("--out-dir", type=Path, default=Path("eval/reports"))
    parser.add_argument("--oracle", action="store_true", help="no API keys; answer-key LLM")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)
    if not (args.data_dir / "claims.jsonl").is_file():
        _err(f"No dataset at {args.data_dir}. Run `make generate` first.")
        return 2
    settings = Settings()
    configure_tracing(settings)
    oracle: Oracle | None = None
    if args.oracle:
        oracle = Oracle()
        llm = LLMClient()
        llm.register(FakeProvider(name="oracle", responder=oracle))
        settings = settings.model_copy(
            update={"cheap_model": "oracle:text", "reasoning_model": "oracle:vision"}
        )
        mode = "oracle"
    else:
        llm = build_client(settings)
        if not llm.providers:
            _err(
                "No LLM API keys found. Add them to your local .env (never to .env.example "
                "or GitHub), or run with --oracle."
            )
            return 2
        mode = f"live cheap={settings.cheap_model} reasoning={settings.reasoning_model}"
    graph = ClaimGraph(build_services(settings, llm=llm))
    claims = sorted(ext_eval.load_claims(args.data_dir), key=lambda c: c.claim_id)[: args.n]
    report = run(graph, claims, args.data_dir, mode, oracle, progress=not args.quiet)
    summary = report.summary()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"pipeline-{'oracle' if args.oracle else 'live'}-n{len(claims)}"
    (args.out_dir / f"{stem}.json").write_text(json.dumps(summary, indent=2) + "\n")
    md = to_markdown(summary)
    (args.out_dir / f"{stem}.md").write_text(md)
    sys.stdout.write(md + "\n")
    _err(f"Reports written to {args.out_dir / stem}.md and .json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
