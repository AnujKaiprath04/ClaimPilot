"""Evaluate retrieval and the policy agent.

    uv run python -m claimpilot.evaluation.policy --n 50 --oracle   # no API keys
    uv run python -m claimpilot.evaluation.policy --n 50            # live LLM

Two parts:
1. Retrieval benchmark (no LLM): 40 assessor questions with known answer
   clauses; recall@1, recall@3 and MRR for vector-only, keyword-only and hybrid.
2. Claim assessment on labelled synthetic claims, using the true documents so
   extraction errors do not mix in: decision accuracy, exact payable amount,
   reason codes, citation correctness and validity, and whether retrieval put
   the clause the answer needed in front of the LLM. Fraud claims are skipped:
   their label is a fraud rejection, which is the fraud agent's job (Phase 4).

`--oracle` answers the LLM questions from the generator's answer key, but only
with clauses that retrieval actually supplied (the validator rejects others),
so it still tests retrieval, validation, rules and citations end to end.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

from claimgen.catalog import CONDITIONS, NON_PAYABLE_NAMES
from claimpilot.agents.policy.agent import PolicyAgent
from claimpilot.agents.policy.models import (
    AssessmentStatus,
    NonPayableLine,
    PolicyJudgement,
    SpecifiedDiseaseJudgement,
)
from claimpilot.config import Settings
from claimpilot.domain import SyntheticClaim
from claimpilot.evaluation.extraction import load_claims
from claimpilot.evaluation.policy_queries import QUERIES
from claimpilot.guardrails.budget import ClaimBudget
from claimpilot.llm import FakeProvider, LLMClient, LLMRequest
from claimpilot.llm.factory import build_client
from claimpilot.observability import configure_tracing
from claimpilot.rag.embed import default_embedder
from claimpilot.rag.retriever import Retriever, SearchMode
from claimpilot.rag.wording import cites, load_wording

LLM_CLAUSES = ("Excl02", "Annexure-I", "C3")
"""Label clauses that depend on an LLM judgement, hence on retrieval."""
ANNEXURE_FOR = {
    "Toiletries kit": "Annexure-I.1",
    "Admission kit": "Annexure-I.2",
    "Registration charges": "Annexure-I.2",
    "Documentation charges": "Annexure-I.2",
    "Attendant food charges": "Annexure-I.3",
    "Gloves (pairs)": "Annexure-I.4",
    "Adult diapers": "Annexure-I.4",
    "Digital thermometer": "Annexure-I.5",
}


def _err(message: str) -> None:
    sys.stderr.write(message + "\n")


# ------------------------------------------------------------------ retrieval
def retrieval_benchmark(retriever: Retriever) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {}
    for mode in SearchMode:
        r1 = r3 = r5 = r10 = mrr = 0.0
        for query, expected in QUERIES:
            ids = [h.clause.clause_id for h in retriever.search(query, 10, mode=mode)]
            rank = next(
                (i + 1 for i, cid in enumerate(ids) if any(cites(cid, e) for e in expected)), None
            )
            r1 += rank == 1
            r3 += rank is not None and rank <= 3
            r5 += rank is not None and rank <= 5
            r10 += rank is not None
            mrr += 1 / rank if rank else 0
        n = len(QUERIES)
        out[mode.value] = {
            "recall_at_1": round(r1 / n, 4),
            "recall_at_3": round(r3 / n, 4),
            "recall_at_5": round(r5 / n, 4),
            "recall_at_10": round(r10 / n, 4),
            "mrr": round(mrr / n, 4),
        }
    return out


# --------------------------------------------------------------------- oracle
class Oracle:
    """Answers the policy questions from the generator's answer key."""

    def __init__(self) -> None:
        self.claim: SyntheticClaim | None = None

    def __call__(self, request: LLMRequest, model: str) -> str:
        if self.claim is None:
            raise RuntimeError("Oracle used before a claim was set")
        ds = self.claim.documents.discharge_summary
        cond = next(c for c in CONDITIONS if c.icd10 == ds.icd10_code)
        listed = cond.waiting_months > 0
        lines = [
            NonPayableLine(
                line_index=i,
                clause_id=ANNEXURE_FOR[li.description],
                rationale="Listed in Annexure-I.",
            )
            for i, li in enumerate(self.claim.documents.hospital_bill.line_items)
            if li.description in NON_PAYABLE_NAMES
        ]
        return PolicyJudgement(
            specified_disease=SpecifiedDiseaseJudgement(
                listed=listed,
                clause_id=("Excl02.i" if cond.waiting_months == 24 else "Excl02.ii")
                if listed
                else None,
                rationale="From the answer key.",
            ),
            is_cataract_treatment=cond.is_cataract,
            non_payable_lines=lines,
        ).model_dump_json()


# --------------------------------------------------------------------- scoring
@dataclass
class Report:
    mode: str
    claims: int = 0
    skipped_fraud: int = 0
    escalated: int = 0
    decision_ok: int = 0
    payable_ok: int = 0
    codes_ok: int = 0
    citations_expected: int = 0
    citations_ok: int = 0
    findings: int = 0
    findings_valid: int = 0
    llm_needed: int = 0
    llm_context_hit: int = 0
    llm_calls: int = 0
    cost_inr: Decimal = Decimal("0")
    by_decision: dict[str, Counter[str]] = field(default_factory=lambda: defaultdict(Counter))
    failures: list[dict[str, Any]] = field(default_factory=list)

    def rate(self, a: int, b: int) -> float | None:
        return round(a / b, 4) if b else None

    def summary(self, retrieval: dict[str, dict[str, float]]) -> dict[str, Any]:
        n = self.claims
        return {
            "mode": self.mode,
            "claims_assessed": n,
            "fraud_claims_skipped": self.skipped_fraud,
            "escalated": self.escalated,
            "decision_accuracy": self.rate(self.decision_ok, n),
            "payable_exact": self.rate(self.payable_ok, n),
            "reason_codes_exact": self.rate(self.codes_ok, n),
            "citation_accuracy": self.rate(self.citations_ok, self.citations_expected),
            "citation_validity": self.rate(self.findings_valid, self.findings),
            "retrieval_context_recall": self.rate(self.llm_context_hit, self.llm_needed),
            "llm_calls_per_claim": round(self.llm_calls / n, 2) if n else 0,
            "cost_inr_per_claim": str((self.cost_inr / n).quantize(Decimal("0.0001")))
            if n
            else "0",
            "confusion": {k: dict(v) for k, v in sorted(self.by_decision.items())},
            "retrieval_benchmark": retrieval,
            "sample_failures": self.failures[:20],
        }


def run(
    agent: PolicyAgent, claims: list[SyntheticClaim], mode: str, oracle: Oracle | None = None
) -> Report:
    wording_ids = {c.clause_id for c in agent.retriever.store.clauses()}
    report = Report(mode=mode)
    for claim in claims:
        if claim.label.is_fraud:
            report.skipped_fraud += 1
            continue
        if oracle is not None:
            oracle.claim = claim
        budget = ClaimBudget(max_calls=6, max_tokens=60_000)
        a = agent.assess(claim.policy, claim.member_id, claim.documents, budget)
        report.claims += 1
        report.llm_calls += a.llm_calls
        report.cost_inr += a.cost_inr
        label = claim.label
        report.by_decision[label.expected_decision.value][
            a.decision.value if a.decision else "escalated"
        ] += 1
        if a.status is AssessmentStatus.ESCALATED:
            report.escalated += 1
        ok_decision = a.decision == label.expected_decision
        ok_payable = abs(a.payable_amount - label.payable_amount) <= 1
        ok_codes = {f.code for f in a.findings} == {r.code for r in label.reasons}
        report.decision_ok += ok_decision
        report.payable_ok += ok_payable
        report.codes_ok += ok_codes
        for r in label.reasons:
            report.citations_expected += 1
            report.citations_ok += any(
                f.code == r.code and cites(f.clause_id, r.clause_ref) for f in a.findings
            )
            if any(cites(r.clause_ref, p) or cites(p, r.clause_ref) for p in LLM_CLAUSES) and (
                a.context_clause_ids or a.decision is None
            ):
                report.llm_needed += 1
                report.llm_context_hit += any(cites(c, r.clause_ref) for c in a.context_clause_ids)
        report.findings += len(a.findings)
        report.findings_valid += sum(f.clause_id in wording_ids for f in a.findings)
        if not (ok_decision and ok_payable and ok_codes):
            report.failures.append(
                {
                    "claim": claim.claim_id,
                    "scenario": label.scenario,
                    "expected": [
                        label.expected_decision.value,
                        str(label.payable_amount),
                        sorted(r.code.value for r in label.reasons),
                    ],
                    "got": [
                        a.decision.value if a.decision else "escalated",
                        str(a.payable_amount),
                        sorted(f.code.value for f in a.findings),
                    ],
                    "escalation": a.escalation_reason,
                }
            )
    return report


def to_markdown(s: dict[str, Any]) -> str:
    def pct(v: float | None) -> str:
        return "-" if v is None else f"{v:.1%}"

    rows = [
        f"# Policy agent eval ({s['mode']})",
        "",
        f"{s['claims_assessed']} non-fraud claims assessed "
        f"({s['fraud_claims_skipped']} fraud claims skipped: Phase 4).",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Decision accuracy (approve / partial / reject) | {pct(s['decision_accuracy'])} |",
        f"| Payable amount exact (within Rs 1) | {pct(s['payable_exact'])} |",
        f"| Reason codes exact | {pct(s['reason_codes_exact'])} |",
        f"| Citation accuracy (right clause for each expected reason) | "
        f"{pct(s['citation_accuracy'])} |",
        f"| Citation validity (cited clause exists in the wording) | "
        f"{pct(s['citation_validity'])} |",
        f"| Retrieval put the needed clause in context | {pct(s['retrieval_context_recall'])} |",
        f"| Escalated | {s['escalated']} |",
        f"| LLM calls per claim | {s['llm_calls_per_claim']} |",
        f"| Cost per claim (Rs) | {s['cost_inr_per_claim']} |",
        "",
        "## Retrieval benchmark (40 assessor questions)",
        "",
        "| Mode | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR |",
        "|---|---|---|---|---|---|",
        *[
            f"| {m} | {pct(v['recall_at_1'])} | {pct(v['recall_at_3'])} | "
            f"{pct(v['recall_at_5'])} | {pct(v['recall_at_10'])} | {v['mrr']:.3f} |"
            for m, v in s["retrieval_benchmark"].items()
        ],
        "",
        "## Expected vs assessed decision",
        "",
        *[f"- {k}: {v}" for k, v in s["confusion"].items()],
        "",
    ]
    return "\n".join(rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--n", type=int, default=50)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--data-dir", type=Path, default=Path("data/synthetic"))
    parser.add_argument("--out-dir", type=Path, default=Path("eval/reports"))
    parser.add_argument("--oracle", action="store_true")
    args = parser.parse_args(argv)
    if not (args.data_dir / "claims.jsonl").is_file():
        _err(f"No dataset at {args.data_dir}. Run `make generate` first.")
        return 2

    settings = Settings()
    configure_tracing(settings)
    retriever = Retriever.in_memory(load_wording(), default_embedder())
    oracle: Oracle | None = None
    if args.oracle:
        oracle = Oracle()
        llm = LLMClient()
        llm.register(FakeProvider(name="oracle", responder=oracle))
        agent = PolicyAgent(llm=llm, retriever=retriever, model="oracle:judge")
        mode = "oracle"
    else:
        llm = build_client(settings)
        if not llm.providers:
            _err(
                "No LLM API keys found. Add GROQ_API_KEY to your local .env (never to "
                ".env.example or GitHub), or run with --oracle."
            )
            return 2
        agent = PolicyAgent.from_settings(settings, llm, retriever)
        mode = f"live {agent.model}"

    claims = load_claims(args.data_dir)
    picked = sorted(
        random.Random(args.seed).sample(claims, min(args.n, len(claims))), key=lambda c: c.claim_id
    )
    report = run(agent, picked, mode, oracle)
    summary = report.summary(retrieval_benchmark(retriever))
    args.out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"policy-{'oracle' if args.oracle else 'live'}-n{len(picked)}"
    (args.out_dir / f"{stem}.json").write_text(json.dumps(summary, indent=2) + "\n")
    markdown = to_markdown(summary)
    (args.out_dir / f"{stem}.md").write_text(markdown)
    sys.stdout.write(markdown + "\n")
    _err(f"Reports written to {args.out_dir / stem}.md and .json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
