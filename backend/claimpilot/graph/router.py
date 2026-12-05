"""Confidence router: decide who finishes a claim, the AI or a person.

Confidence is computed from evidence, never asked of a model:

- extraction: the lowest confidence among the fields the decision depends on
  (dates, amounts, diagnosis code, bill lines, member id). One misread amount is
  enough to make the decision wrong, so the minimum is used, not the mean;
- policy: 1.0 when only rules decided; 0.92 when an LLM judgement moved money
  (a non-payable item, a specified-disease list); 0.05 less per failed attempt.

A claim is finished automatically only if nothing on the list below applies.
Every reason that applies is recorded, so the reviewer sees all of them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal

from claimpilot.agents.decision.models import ClaimDecision, ConfidenceBreakdown
from claimpilot.agents.extract.models import ClaimExtraction
from claimpilot.agents.policy.models import PolicyAssessment
from claimpilot.config import Settings
from claimpilot.domain import Decision, Route
from claimpilot.domain.common import format_inr
from claimpilot.fraud.agent import FraudAssessment

CRITICAL_FIELDS = re.compile(
    r"^(claim_form\.(policy_number|patient\.member_id|admission_date|discharge_date"
    r"|claimed_amount|is_accident)"
    r"|hospital_bill\.(admission_date|discharge_date"
    r"|line_items\[\d+\]\.(description|category|amount))"
    r"|discharge_summary\.(icd10_code|primary_diagnosis|procedures\[\d+\]))$"
)
LLM_FINDING_CONFIDENCE = 0.92
RETRY_PENALTY = 0.05


@dataclass(frozen=True, slots=True)
class RouterConfig:
    min_confidence: float = 0.85
    auto_approve_max_inr: Decimal = Decimal("100000")
    auto_reject_enabled: bool = False

    @classmethod
    def from_settings(cls, s: Settings) -> RouterConfig:
        return cls(s.auto_decision_min_confidence, s.auto_approve_max_inr, s.auto_reject_enabled)


def confidence(extraction: ClaimExtraction, policy: PolicyAssessment | None) -> ConfidenceBreakdown:
    fields = [f for d in extraction.documents for f in d.fields if CRITICAL_FIELDS.match(f.path)]
    weakest = min(fields, key=lambda f: f.confidence, default=None)
    ext = weakest.confidence if weakest else 0.0
    pol = 0.0
    if policy is not None and policy.decision is not None:
        pol = LLM_FINDING_CONFIDENCE if any(f.source == "llm" for f in policy.findings) else 1.0
        pol = max(0.0, pol - RETRY_PENALTY * len(policy.errors))
    return ConfidenceBreakdown(
        extraction=round(ext, 4),
        policy=round(pol, 4),
        overall=round(ext * pol, 4),
        weakest_field=weakest.path if weakest else None,
    )


def _fraud_reasons(extraction: ClaimExtraction, fraud: FraudAssessment | None) -> list[str]:
    if fraud is None:
        return ["Fraud check did not run"] if extraction.content is not None else []
    why = [f"Fraud risk is {fraud.band.value} (score {fraud.score:.2f})"] * (
        fraud.needs_investigation
    )
    return why + [f"Rule flag: {f.pattern.value} ({f.clause_id})" for f in fraud.flags]


def _decision_reasons(
    d: ClaimDecision, policy: PolicyAssessment | None, cfg: RouterConfig
) -> list[str]:
    why = []
    if d.decision in (Decision.APPROVE, Decision.PARTIAL) and (
        d.payable_amount > cfg.auto_approve_max_inr
    ):
        why.append(
            f"Payout Rs {format_inr(d.payable_amount)} is above the automatic limit of "
            f"Rs {format_inr(cfg.auto_approve_max_inr)}"
        )
    if d.decision is Decision.REJECT:
        if not cfg.auto_reject_enabled:
            why.append("Rejections are signed off by a person")
        elif policy is None or any(f.source == "llm" for f in policy.findings):
            why.append("Rejection rests on an LLM judgement")
    return why


def route(
    d: ClaimDecision,
    extraction: ClaimExtraction,
    policy: PolicyAssessment | None,
    fraud: FraudAssessment | None,
    cfg: RouterConfig,
    *,
    budget_note: str | None = None,
) -> ClaimDecision:
    conf = confidence(extraction, policy)
    why = [f"No recommendation: {e}" for e in d.escalation_reasons] if d.decision is None else []
    why += _fraud_reasons(extraction, fraud)
    why += [
        f"Documents disagree: {i.message}" for i in extraction.issues if i.severity == "warning"
    ]
    if d.decision is not None and conf.overall < cfg.min_confidence:
        why.append(
            f"Confidence {conf.overall:.2f} is below {cfg.min_confidence:.2f}"
            + (f" (weakest field: {conf.weakest_field})" if conf.weakest_field else "")
        )
    why += _decision_reasons(d, policy, cfg)
    if budget_note:
        why.append(budget_note)

    if why:
        chosen = Route.HUMAN_REVIEW
    elif d.decision is Decision.REJECT:
        chosen = Route.AUTO_REJECT
    else:
        chosen = Route.AUTO_APPROVE
    return d.model_copy(update={"confidence": conf, "route": chosen, "route_reasons": tuple(why)})
