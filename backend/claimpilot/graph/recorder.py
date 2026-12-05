"""Write what the graph does to Postgres: one agent_steps row per node, the AI
outcome and final outcome on the claim row, reviewer actions, and audit events
for the moments that matter (decided, sent to review, finalised)."""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from claimpilot.agents.decision.models import ClaimDecision, FinalOutcome, ReviewAction, ReviewInput
from claimpilot.agents.extract.models import ClaimExtraction
from claimpilot.agents.policy.models import PolicyAssessment
from claimpilot.audit import AuditEvent, record
from claimpilot.db.models import (
    ActorType,
    AgentStep,
    Claim,
    Document,
    ExtractedField,
    ReviewActionType,
    StepStatus,
)
from claimpilot.db.models import ReviewAction as ReviewActionRow
from claimpilot.domain import ClaimForm, ClaimStatus, Route
from claimpilot.fraud.agent import FraudAssessment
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
    review_sla_hours: int = 24
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)
    _sequences: dict[uuid.UUID, int] = field(default_factory=dict, init=False, repr=False)

    @staticmethod
    def _claim(session: Session, claim_id: str) -> Claim:
        claim = session.scalars(select(Claim).where(Claim.claim_number == claim_id)).one_or_none()
        if claim is None:
            raise LookupError(f"claim {claim_id} is not in the database")
        return claim

    def _next_sequence(self, s: Session, run: uuid.UUID) -> int:
        """Parallel nodes (policy, fraud) record at the same moment, so sequence
        numbers are handed out under a lock rather than read from the table."""
        with self._lock:
            if run not in self._sequences:
                self._sequences[run] = (
                    s.scalar(
                        select(func.coalesce(func.max(AgentStep.sequence), 0)).where(
                            AgentStep.run_id == run
                        )
                    )
                    or 0
                )
            self._sequences[run] += 1
            return self._sequences[run]

    def step(self, claim_id: str, run_id: str, log: StepLog) -> None:
        with self.open_session() as s:
            claim = self._claim(s, claim_id)
            run = uuid.UUID(run_id)
            s.add(
                AgentStep(
                    claim_id=claim.id,
                    run_id=run,
                    sequence=self._next_sequence(s, run),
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

    def extracted(self, claim_id: str, extraction: ClaimExtraction) -> None:
        """Extracted fields with confidence and box, one row each, per uploaded document.
        Documents are matched by stored file name (`<document id>.<ext>`)."""
        with self.open_session() as s:
            claim = self._claim(s, claim_id)
            docs = {
                str(d.id): d
                for d in s.scalars(select(Document).where(Document.claim_id == claim.id))
            }
            for ext in extraction.documents:
                if isinstance(ext.content, ClaimForm):
                    claim.claimed_amount = ext.content.claimed_amount
                doc = docs.get(Path(ext.file_name).stem)
                if doc is None:
                    continue
                doc.document_type = ext.document_type
                version = ext.prompt_id or "none"
                for f in ext.fields:
                    s.add(
                        ExtractedField(
                            claim_id=claim.id,
                            document_id=doc.id,
                            field_path=f.path,
                            value={"value": f.value, "band": f.band.value, "match": f.match},
                            confidence=f.confidence,
                            bbox=f.bbox.model_dump(mode="json") if f.bbox else None,
                            extractor_version=version[:60],
                        )
                    )
            s.flush()

    def decided(
        self,
        claim_id: str,
        decision: ClaimDecision,
        usage: Usage,
        policy: PolicyAssessment | None = None,
        fraud: FraudAssessment | None = None,
    ) -> None:
        with self.open_session() as s:
            claim = self._claim(s, claim_id)
            claim.ai_result = {
                "decision": decision.model_dump(mode="json"),
                "policy": policy.model_dump(mode="json") if policy else None,
                "fraud": fraud.model_dump(mode="json") if fraud else None,
            }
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
            if decision.route is Route.HUMAN_REVIEW:
                claim.status = ClaimStatus.IN_REVIEW
                claim.sla_due_at = datetime.now(UTC) + timedelta(hours=self.review_sla_hours)
            else:
                claim.status = ClaimStatus.PROCESSING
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
