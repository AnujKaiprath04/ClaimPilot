"""Inputs and outputs of the policy agent."""

from __future__ import annotations

from decimal import Decimal
from enum import StrEnum
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from claimpilot.domain import Decision, Money, ReasonCode


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ------------------------------------------------------------------ LLM output
class SpecifiedDiseaseJudgement(_Model):
    listed: bool
    """True if the diagnosis or the treatment is on a specified-disease list (Excl02)."""
    clause_id: str | None
    """The list clause it is on, e.g. "Excl02.i", or null if not listed."""
    rationale: str


class NonPayableLine(_Model):
    line_index: int
    clause_id: str
    """The Annexure-I clause that names this item."""
    rationale: str


class PolicyJudgement(_Model):
    """What the LLM decides. Everything else (limits, arithmetic, dates) is rules."""

    specified_disease: SpecifiedDiseaseJudgement
    is_cataract_treatment: bool
    non_payable_lines: list[NonPayableLine]


# ---------------------------------------------------------------------- output
class AssessmentStatus(StrEnum):
    OK = "ok"
    ESCALATED = "escalated"


class PolicyFinding(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    code: ReasonCode
    clause_id: str
    clause_title: str
    clause_excerpt: str
    detail: str
    amount_deducted: Money | None = None
    source: Literal["rule", "llm"] = "rule"
    """'llm' when an LLM judgement (e.g. "this item is non-payable") triggered it."""


class PolicyAssessment(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    status: AssessmentStatus
    decision: Decision | None = None
    claimed_amount: Money = Decimal("0")
    admissible_amount: Money = Decimal("0")
    payable_amount: Money = Decimal("0")
    findings: tuple[PolicyFinding, ...] = ()
    context_clause_ids: tuple[str, ...] = ()
    """Clauses retrieved and shown to the LLM, for audit and citation checks."""
    judgement: PolicyJudgement | None = None
    prompt_id: str | None = None
    llm_calls: int = 0
    cost_inr: Decimal = Decimal("0")
    escalation_reason: str = ""
    errors: tuple[str, ...] = Field(default=())

    @model_validator(mode="after")
    def _decision_needs_citation(self) -> Self:
        if self.decision is not None and not self.findings:
            raise ValueError("a decision must cite at least one policy clause")
        if self.status is AssessmentStatus.ESCALATED and self.decision is not None:
            raise ValueError("an escalated assessment carries no decision")
        return self
