"""Write what the graph does to Postgres: one agent_steps row per node, the AI
outcome and final outcome on the claim row, reviewer actions, and audit events
for the moments that matter (decided, sent to review, finalised)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from claimpilot.agents.decision.models import ClaimDecision, FinalOutcome, ReviewAction, ReviewInput
from claimpilot.audit import AuditEvent, record
from claimpilot.db.models import (
    ActorType,
    AgentStep,
    Claim,
    ReviewActionType,
    StepStatus,
)
from claimpilot.db.models import ReviewAction as ReviewActionRow
from claimpilot.domain import ClaimStatus, Route
from claimpilot.graph.state import StepLog, Usage

AGENT_ID = "claim_graph@v1"
FINAL_STATUS = {
    "approved": ClaimStatus.APPROVED,
    "partially_approved": ClaimStatus.PARTIALLY_APPROVED,
    "rejected": ClaimStatus.REJECTED,
    "info_requested": ClaimStatus.INFO_REQUESTED,
}


@dataclass
class DbRecorder:
    open_session: Callable[[], AbstractContextManager[Session]]
    """Returns a transactional session scope (commits on exit)."""

    @staticmethod
    def _claim(session: Session, claim_id: str) -> Claim:
        claim = session.scalars(select(Claim).where(Claim.claim_number == claim_id)).one_or_none()
        if claim is None:
            raise LookupError(f"claim {claim_id} is not in the database")
        return claim

    def step(self, claim_id: str, run_id: str, log: StepLog) -> None:
        with self.open_session() as s:
            claim = self._claim(s, claim_id)
            run = uuid.UUID(run_id)
            seq = (
                s.scalar(
                    select(func.coalesce(func.max(AgentStep.sequence), 0)).where(
                        AgentStep.run_id == run
                    )
                )
                or 0
            )
            s.add(
                AgentStep(
                    claim_id=claim.id,
                    run_id=run,
                    sequence=seq + 1,
                    node=log.node,
                    status=StepStatus(log.status),
                    input={"claim_id": claim_id},
                    output=log.summary,
                    error=log.error,
                    model=",".join(log.models) or None,
                    prompt_version=",".join(log.prompts) or None,
                    input_tokens=log.usage.input_tokens,
                    output_tokens=log.usage.output_tokens,
                    cost_inr=log.usage.cost_inr,
                    latency_ms=log.latency_ms,
                    started_at=log.started_at,
                    finished_at=log.finished_at,
                )
            )
            s.flush()

    def decided(self, claim_id: str, decision: ClaimDecision, usage: Usage) -> None:
        with self.open_session() as s:
            claim = self._claim(s, claim_id)
            claim.ai_decision = decision.decision
            claim.ai_payable_amount = decision.payable_amount if decision.decision else None
            claim.ai_confidence = decision.confidence.overall if decision.confidence else None
            claim.route = decision.route
            claim.risk_score = decision.fraud_score
            claim.llm_calls, claim.tokens_used, claim.cost_inr = (
                usage.calls,
                usage.tokens,
                usage.cost_inr,
            )
            claim.status = (
                ClaimStatus.IN_REVIEW
                if decision.route is Route.HUMAN_REVIEW
                else ClaimStatus.PROCESSING
            )
            record(
                s,
                AuditEvent(
                    actor_type=ActorType.AGENT,
                    actor_id=AGENT_ID,
                    event_type="claim.decided",
                    claim_id=claim.id,
                    payload={
                        "decision": decision.decision.value if decision.decision else None,
                        "payable_amount": str(decision.payable_amount),
                        "cited_clauses": list(decision.cited_clauses),
                        "route": decision.route.value if decision.route else None,
                        "route_reasons": list(decision.route_reasons),
                        "confidence": decision.confidence.overall if decision.confidence else None,
                        "fraud_score": decision.fraud_score,
                        "llm_calls": usage.calls,
                        "cost_inr": str(usage.cost_inr),
                    },
                ),
            )

    def finished(self, claim_id: str, outcome: FinalOutcome, review: ReviewInput | None) -> None:
        with self.open_session() as s:
            claim = self._claim(s, claim_id)
            claim.status = FINAL_STATUS[outcome.status]
            claim.final_decision = outcome.decision
            claim.final_payable_amount = outcome.payable_amount if outcome.decision else None
            actor = (ActorType.AGENT, AGENT_ID)
            if review is not None:
                reviewer = uuid.UUID(review.reviewer_id)
                actor = (ActorType.HUMAN, review.reviewer_id)
                s.add(
                    ReviewActionRow(
                        claim_id=claim.id,
                        reviewer_id=reviewer,
                        action=_action_type(review, outcome),
                        ai_recommendation=outcome.ai_decision,
                        is_override=outcome.is_override,
                        override_reason_code=review.reason_code.value
                        if review.reason_code
                        else None,
                        note=review.note or None,
                        payable_amount=outcome.payable_amount if outcome.decision else None,
                    )
                )
            record(
                s,
                AuditEvent(
                    actor_type=actor[0],
                    actor_id=actor[1],
                    event_type="claim.finalized",
                    claim_id=claim.id,
                    payload={
                        "status": outcome.status,
                        "decision": outcome.decision.value if outcome.decision else None,
                        "payable_amount": str(outcome.payable_amount),
                        "override": outcome.is_override,
                        "note": outcome.note,
                    },
                ),
            )


def _action_type(review: ReviewInput, outcome: FinalOutcome) -> ReviewActionType:
    if review.action is ReviewAction.REQUEST_INFO:
        return ReviewActionType.REQUEST_INFO
    if outcome.decision is None:
        raise ValueError("a review without request_info must end in a decision")
    return ReviewActionType(outcome.decision.value)
