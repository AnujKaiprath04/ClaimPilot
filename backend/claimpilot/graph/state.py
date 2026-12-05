"""What flows through the claim graph. Every value is a typed, serialisable model,
so a claim paused for review can be saved and resumed in another process."""

from __future__ import annotations

import operator
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal, TypedDict

from pydantic import BaseModel, ConfigDict, Field

from claimpilot.agents.decision.models import ClaimDecision, FinalOutcome, ReviewInput
from claimpilot.agents.extract.models import ClaimExtraction
from claimpilot.agents.policy.models import PolicyAssessment
from claimpilot.domain import Policy
from claimpilot.fraud.agent import FraudAssessment
from claimpilot.guardrails.budget import ClaimBudget


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class DocumentRef(_Model):
    file_name: str
    path: str
    """Where the uploaded bytes are stored. Bytes are never kept in graph state."""


class ClaimInput(_Model):
    claim_id: str
    policy: Policy
    member_id: str
    documents: tuple[DocumentRef, ...] = Field(min_length=1)


class Usage(_Model):
    """LLM usage for the whole claim, summed across nodes (parallel ones included)."""

    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_inr: Decimal = Decimal("0")

    @property
    def tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            calls=self.calls + other.calls,
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            cost_inr=self.cost_inr + other.cost_inr,
        )

    @classmethod
    def of(cls, budget: ClaimBudget) -> Usage:
        return cls(
            calls=len(budget.calls),
            input_tokens=sum(c.input_tokens for c in budget.calls),
            output_tokens=sum(c.output_tokens for c in budget.calls),
            cost_inr=budget.cost_inr,
        )


def add_usage(a: Usage | None, b: Usage | None) -> Usage:
    return (a or Usage()) + (b or Usage())


class StepLog(_Model):
    """One node run, as stored in agent_steps and shown in the claim timeline."""

    node: str
    status: Literal["succeeded", "escalated", "failed"]
    started_at: datetime
    finished_at: datetime
    latency_ms: int
    usage: Usage = Usage()
    models: tuple[str, ...] = ()
    prompts: tuple[str, ...] = ()
    summary: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None


class ClaimState(TypedDict, total=False):
    claim: ClaimInput
    run_id: str
    extraction: ClaimExtraction
    policy_assessment: PolicyAssessment
    fraud: FraudAssessment
    decision: ClaimDecision
    review: ReviewInput
    outcome: FinalOutcome
    budget_note: str
    usage: Annotated[Usage, add_usage]
    steps: Annotated[list[StepLog], operator.add]
    failures: Annotated[list[str], operator.add]
