"""Decision agent: one recommendation per claim, built from the other agents' work.

The decision is rules over evidence that is already cited:

- no readable documents or no policy assessment: no decision, a human decides;
- otherwise the policy agent's decision and payable amount, with its findings
  as the reasons;
- a high fraud score turns the recommendation into a rejection under the fraud
  clause (G2), but only as a recommendation: such claims always go to a human
  (see `router.py`).

The LLM is used for words only: a summary for the reviewer and a message for
the claimant. Its text is checked (clause ids and rupee amounts must come from
the facts, no fraud talk to the claimant, no personal-data tokens); if it fails
the checks twice, or the budget is spent, a template is used instead. The
decision never depends on that call.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from claimpilot.agents.decision.models import ClaimDecision, Explanation, ExplanationOut
from claimpilot.agents.extract.models import ClaimExtraction
from claimpilot.agents.policy.models import AssessmentStatus, PolicyAssessment
from claimpilot.domain import Decision, DecisionReason, ReasonCode
from claimpilot.domain.common import format_inr
from claimpilot.fraud.agent import FraudAssessment, RiskBand
from claimpilot.guardrails.budget import ClaimBudget
from claimpilot.guardrails.structured import complete_structured
from claimpilot.llm import LLMClient, LLMRequest, Message
from claimpilot.prompts import load_prompt
from claimpilot.rag.wording import cites

FRAUD_CLAUSE = "G2"
CLAUSE_RE = re.compile(
    r"\b(SCH\.\d+|DEF\.\d+|Excl\d{2}(?:\.[ivx]+)?|C\d+(?:\.[ivx]+)?|G\d+|Annexure-I(?:\.\d+)?)"
)
AMOUNT_RE = re.compile(r"(?:Rs\.?|INR|₹)\s?([\d,]+(?:\.\d+)?)")
PII_TOKEN_RE = re.compile(r"\[[A-Z]+_\d+\]")
FRAUD_WORDS = re.compile(r"fraud|suspicio|risk score|investigat", re.IGNORECASE)


def _rs(amount: Decimal) -> str:
    return f"Rs {format_inr(amount)}"


def combine(
    claim_id: str,
    extraction: ClaimExtraction,
    policy: PolicyAssessment | None,
    fraud: FraudAssessment | None,
) -> ClaimDecision:
    """The recommendation, before explanation, confidence and routing."""
    escalations = list(extraction.escalation_reasons)
    alerts = [f"{i.message}" for i in extraction.issues if i.severity == "warning"]
    claimed = extraction.content.claim_form.claimed_amount if extraction.content else Decimal("0")
    if fraud is not None:
        alerts += [f"Fraud flag ({f.clause_id}): {f.detail}" for f in fraud.flags]
        if fraud.needs_investigation:
            top = "; ".join(f.text for f in fraud.factors[:3])
            alerts.append(f"Fraud risk {fraud.score:.2f} ({fraud.band.value}). {top}.")
        alerts += [f"Similar earlier claim {s.claim_id}: {s.summary}" for s in fraud.similar_claims]
    elif extraction.content is not None:
        alerts.append("Fraud check did not run.")

    if policy is None or policy.status is AssessmentStatus.ESCALATED or policy.decision is None:
        if policy is not None and policy.escalation_reason:
            escalations.append(f"policy check: {policy.escalation_reason}")
        if extraction.content is not None and policy is None:
            escalations.append("policy check did not run")
        return ClaimDecision(
            claim_id=claim_id,
            decision=None,
            claimed_amount=claimed,
            fraud_score=fraud.score if fraud else None,
            fraud_band=fraud.band.value if fraud else None,
            alerts=tuple(alerts),
            escalation_reasons=tuple(escalations or ["no decision could be reached"]),
        )

    reasons = [
        DecisionReason(
            code=f.code, clause_ref=f.clause_id, detail=f.detail, amount_deducted=f.amount_deducted
        )
        for f in policy.findings
    ]
    decision, payable = policy.decision, policy.payable_amount
    if fraud is not None and fraud.band is RiskBand.HIGH:
        alerts.append(
            f"Without the fraud concern the policy would {policy.decision.value} and pay "
            f"{_rs(policy.payable_amount)}."
        )
        reasons = [
            DecisionReason(
                code=ReasonCode.FRAUD_SUSPECTED,
                clause_ref=FRAUD_CLAUSE,
                detail=f"Fraud model score {fraud.score:.2f} is in the high-risk band; "
                + "; ".join(f.text for f in fraud.factors[:3]),
            )
        ]
        decision, payable = Decision.REJECT, Decimal("0")
    cited = {r.clause_ref for r in reasons}
    if fraud is not None and fraud.needs_investigation:
        cited |= set(fraud.cited_clauses)
    return ClaimDecision(
        claim_id=claim_id,
        decision=decision,
        claimed_amount=policy.claimed_amount,
        payable_amount=payable,
        reasons=tuple(reasons),
        cited_clauses=tuple(sorted(cited)),
        fraud_score=fraud.score if fraud else None,
        fraud_band=fraud.band.value if fraud else None,
        alerts=tuple(alerts),
        escalation_reasons=tuple(escalations),
    )


def facts(d: ClaimDecision, held_for_review: bool) -> str:
    """Everything the explanation may say. No personal data is in a ClaimDecision."""
    lines = [
        f"recommendation: {d.decision.value if d.decision else 'no decision'}",
        f"claimed amount: {_rs(d.claimed_amount)}",
        f"payable amount: {_rs(d.payable_amount)}",
        f"held for human review: {'yes' if held_for_review else 'no'}",
        "reasons:",
    ]
    for r in d.reasons:
        amount = f" (deducted {_rs(r.amount_deducted)})" if r.amount_deducted else ""
        lines.append(f"- [{r.clause_ref}] {r.code.value}: {r.detail}{amount}")
    if d.alerts:
        lines.append("flagged for the reviewer (do not tell the claimant):")
        lines += [f"- {a}" for a in d.alerts]
    if d.escalation_reasons:
        lines.append("why a person must decide:")
        lines += [f"- {e}" for e in d.escalation_reasons]
    return "\n".join(lines)


def _amount(text: str) -> Decimal | None:
    try:
        return Decimal(text.replace(",", ""))
    except InvalidOperation:
        return None


def explanation_checker(d: ClaimDecision) -> Callable[[ExplanationOut], None]:
    allowed_amounts = {d.claimed_amount, d.payable_amount} | {
        r.amount_deducted for r in d.reasons if r.amount_deducted is not None
    }
    allowed_amounts |= {_amount(m) for a in d.alerts for m in AMOUNT_RE.findall(a)} - {None}  # type: ignore[arg-type]

    def check(out: ExplanationOut) -> None:
        problems = []
        for name, text in (
            ("reviewer_summary", out.reviewer_summary),
            ("claimant_message", out.claimant_message),
        ):
            for cid in CLAUSE_RE.findall(text):
                if not any(cites(cid, c) or cites(c, cid) for c in d.cited_clauses):
                    problems.append(f"{name} cites {cid}, which is not among the reasons")
            for raw in AMOUNT_RE.findall(text):
                value = _amount(raw)
                if value is None or all(abs(value - a) > 1 for a in allowed_amounts):
                    problems.append(f"{name} mentions an amount (Rs {raw}) not in the facts")
            if PII_TOKEN_RE.search(text):
                problems.append(f"{name} contains a placeholder token")
        if FRAUD_WORDS.search(out.claimant_message):
            problems.append("claimant_message must not mention fraud, suspicion or risk scores")
        if problems:
            raise ValueError("; ".join(problems))

    return check


def template_explanation(d: ClaimDecision, held_for_review: bool) -> Explanation:
    """Used when the LLM is unavailable, over budget, or its text failed the checks."""
    cites_text = ", ".join(f"[{c}]" for c in d.cited_clauses)
    if d.decision is None:
        summary = "No recommendation: " + "; ".join(d.escalation_reasons) + "."
    else:
        summary = (
            f"Recommend {d.decision.value}: pay {_rs(d.payable_amount)} of "
            f"{_rs(d.claimed_amount)} claimed. "
            + " ".join(f"[{r.clause_ref}] {r.detail}" for r in d.reasons)
        )
    if d.alerts:
        summary += " Flagged: " + " ".join(d.alerts)
    if held_for_review or d.decision is None:
        message = (
            "Your claim has been received and is being reviewed by our claims team. "
            "We will contact you with the outcome."
        )
    elif d.decision is Decision.REJECT:
        message = f"We are unable to pay this claim under the policy terms {cites_text}."
    else:
        message = (
            f"We will pay {_rs(d.payable_amount)} of the {_rs(d.claimed_amount)} you "
            f"claimed. The difference follows the policy terms {cites_text}."
        )
    return Explanation(reviewer_summary=summary, claimant_message=message, source="template")


@dataclass
class DecisionAgent:
    llm: LLMClient | None
    model: str
    max_retries: int = 1
    prompt_version: str = "v1"

    def explain(
        self, d: ClaimDecision, budget: ClaimBudget, *, held_for_review: bool
    ) -> Explanation:
        if self.llm is None:
            return template_explanation(d, held_for_review)
        prompt = load_prompt("decision/explain", self.prompt_version)
        request = LLMRequest(
            system=prompt.text,
            messages=(Message.user("<facts>\n" + facts(d, held_for_review) + "\n</facts>"),),
            json_schema=ExplanationOut.model_json_schema(),
            schema_name="decision_explanation",
            max_tokens=800,
            purpose=prompt.id,
        )
        result = complete_structured(
            self.llm,
            request,
            self.model,
            ExplanationOut,
            budget,
            max_retries=self.max_retries,
            post_validate=explanation_checker(d),
        )
        if result.value is None:
            return template_explanation(d, held_for_review)
        return Explanation(
            reviewer_summary=result.value.reviewer_summary,
            claimant_message=result.value.claimant_message,
            source="llm",
            prompt_id=prompt.id,
        )
