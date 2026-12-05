"""The claim decision: what the AI recommends, why, how sure it is, and where it goes next."""

from __future__ import annotations

from decimal import Decimal
from enum import StrEnum
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from claimpilot.domain import Decision, DecisionReason, Money, ReasonCode, Route


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ExplanationOut(BaseModel):
    """What the LLM writes. The decision itself is never the LLM's."""

    model_config = ConfigDict(extra="forbid")

    reviewer_summary: str = Field(description="2-4 sentences for the claims reviewer")
    claimant_message: str = Field(description="Plain-language message to the policyholder")


class Explanation(_Model):
    reviewer_summary: str
    claimant_message: str
    source: Literal["llm", "template"]
    prompt_id: str | None = None


class ConfidenceBreakdown(_Model):
    extraction: float = Field(ge=0, le=1)
    """Lowest confidence among the fields the decision depends on."""
    policy: float = Field(ge=0, le=1)
    """1.0 when only rules decided; lower when an LLM judgement moved money or needed retries."""
    overall: float = Field(ge=0, le=1)
    weakest_field: str | None = None


class ClaimDecision(_Model):
    """The AI's recommendation. `decision` is None when it could not reach one."""

    claim_id: str
    decision: Decision | None
    claimed_amount: Money = Decimal("0")
    payable_amount: Money = Decimal("0")
    reasons: tuple[DecisionReason, ...] = ()
    cited_clauses: tuple[str, ...] = ()
    fraud_score: float | None = None
    fraud_band: str | None = None
    alerts: tuple[str, ...] = ()
    """Things a reviewer must look at (fraud flags, document mismatches)."""
    escalation_reasons: tuple[str, ...] = ()
    """Why no decision could be reached (unreadable document, budget, LLM failure)."""
    explanation: Explanation | None = None
    confidence: ConfidenceBreakdown | None = None
    route: Route | None = None
    route_reasons: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _grounded(self) -> Self:
        if self.decision is not None and not self.cited_clauses:
            raise ValueError("a decision must cite at least one policy clause")
        if self.decision is not None and not {r.clause_ref for r in self.reasons} <= set(
            self.cited_clauses
        ):
            raise ValueError("every reason's clause must be in cited_clauses")
        if self.decision is Decision.REJECT and self.payable_amount != 0:
            raise ValueError("a rejection pays nothing")
        if self.payable_amount > self.claimed_amount:
            raise ValueError("payable amount exceeds the claimed amount")
        if self.decision is None and self.route not in (None, Route.HUMAN_REVIEW):
            raise ValueError("a claim without a decision can only go to a human")
        return self


class ReviewAction(StrEnum):
    ACCEPT = "accept"
    """Agree with the AI recommendation as it stands."""
    OVERRIDE = "override"
    """Replace the decision and/or amount; needs a reason code and a note."""
    REQUEST_INFO = "request_info"
    """Ask the claimant for more documents; the claim stays open."""


class ReviewInput(_Model):
    """A reviewer's answer to a paused claim."""

    reviewer_id: str = Field(min_length=1)
    action: ReviewAction
    decision: Decision | None = None
    payable_amount: Money | None = None
    reason_code: ReasonCode | None = None
    note: str = ""

    @model_validator(mode="after")
    def _complete(self) -> Self:
        if self.action is ReviewAction.OVERRIDE:
            if self.decision is None or self.payable_amount is None:
                raise ValueError("an override needs a decision and a payable amount")
            if self.reason_code is None:
                raise ValueError("an override needs a reason code")
            if not self.note.strip():
                raise ValueError("an override needs a note explaining it")
            if self.decision is Decision.REJECT and self.payable_amount != 0:
                raise ValueError("a rejection pays nothing")
        if self.action is ReviewAction.REQUEST_INFO and not self.note.strip():
            raise ValueError("say which information is needed")
        return self


FinalStatus = Literal["approved", "partially_approved", "rejected", "info_requested"]


class FinalOutcome(_Model):
    claim_id: str
    status: FinalStatus
    decision: Decision | None
    payable_amount: Money
    decided_by: str
    """'ai' for automatic routes, otherwise the reviewer id."""
    is_override: bool = False
    ai_decision: Decision | None = None
    ai_payable_amount: Money | None = None
    note: str = ""
