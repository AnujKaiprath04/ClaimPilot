"""What the routes do, kept out of the route functions so it can be tested directly."""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from claimpilot.agents.decision.agent import template_explanation
from claimpilot.agents.decision.models import ClaimDecision, ReviewInput
from claimpilot.agents.policy.models import PolicyAssessment
from claimpilot.app.context import AppContext
from claimpilot.app.schemas import (
    ClaimantClaim,
    ClaimDetail,
    ClaimSummary,
    DocumentOut,
    FieldOut,
    QueueItem,
    ReviewOut,
    StepOut,
)
from claimpilot.db.models import (
    AgentStep,
    Claim,
    Document,
    ExtractedField,
    PolicyRecord,
    ReviewAction,
)
from claimpilot.domain import BoundingBox, ClaimStatus, Policy
from claimpilot.domain.common import format_inr
from claimpilot.fraud.agent import FraudAssessment
from claimpilot.graph.state import ClaimInput, DocumentRef

log = logging.getLogger(__name__)
OPEN_STATUSES = (ClaimStatus.SUBMITTED, ClaimStatus.PROCESSING)


def new_claim_number() -> str:
    return f"CP-{datetime.now(UTC):%Y%m%d}-{uuid.uuid4().hex[:6].upper()}"


def policy_from_record(rec: PolicyRecord) -> Policy:
    return Policy.model_validate(
        {
            "policy_number": rec.policy_number,
            "insurer_name": rec.insurer_name,
            "holder_name": rec.holder_name,
            "phone": rec.holder_phone,
            "sum_insured": rec.sum_insured,
            "inception_date": rec.inception_date,
            "period_start": rec.period_start,
            "period_end": rec.period_end,
            "members": rec.members["members"],
            "terms": rec.terms,
        }
    )


def policy_record(p: Policy) -> dict[str, object]:
    """Column values for a PolicyRecord, from a domain policy."""
    return {
        "policy_number": p.policy_number,
        "product_code": "AROGYA_SANJEEVANI",
        "insurer_name": p.insurer_name,
        "holder_name": p.holder_name,
        "holder_phone": p.phone,
        "sum_insured": p.sum_insured,
        "inception_date": p.inception_date,
        "period_start": p.period_start,
        "period_end": p.period_end,
        "terms": p.terms.model_dump(mode="json"),
        "members": {"members": [m.model_dump(mode="json") for m in p.members]},
    }


def get_claim(session: Session, claim_number: str) -> Claim | None:
    return session.scalars(select(Claim).where(Claim.claim_number == claim_number)).one_or_none()


def documents(session: Session, claim: Claim) -> list[Document]:
    return list(
        session.scalars(
            select(Document).where(Document.claim_id == claim.id).order_by(Document.uploaded_at)
        )
    )


def claim_input(claim: Claim, local: dict[str, Path], docs: list[Document]) -> ClaimInput:
    """The graph's input; `local` maps each document's storage URI to a file on disk."""
    return ClaimInput(
        claim_id=claim.claim_number,
        policy=policy_from_record(claim.policy),
        member_id=claim.member_id,
        documents=tuple(
            DocumentRef(file_name=local[d.storage_uri].name, path=str(local[d.storage_uri]))
            for d in docs
        ),
    )


# ------------------------------------------------------------------ processing
def process(ctx: AppContext, claim_number: str, attempt: int = 1) -> None:
    """Run one claim through the graph (called by a queue worker). Raises on failure;
    the worker retries the job and, after the last attempt, records the failure."""
    if attempt > 1:
        if ctx.graph.awaiting_review(claim_number):
            return  # the earlier attempt got as far as the review pause
        # Start clean: no half-run graph state and no fields from the failed attempt.
        ctx.graph.reset(claim_number)
        with ctx.session() as s:
            claim = get_claim(s, claim_number)
            if claim is not None:
                s.execute(delete(ExtractedField).where(ExtractedField.claim_id == claim.id))
    with ctx.session() as s:
        claim = get_claim(s, claim_number)
        if claim is None:
            raise LookupError(claim_number)
        claim.status = ClaimStatus.PROCESSING
        uris = [d.storage_uri for d in documents(s, claim)]
    with ctx.store.local_copies(uris) as local:
        with ctx.session() as s:
            claim = get_claim(s, claim_number)
            if claim is None:
                raise LookupError(claim_number)
            data = claim_input(claim, local, documents(s, claim))
        ctx.graph.start(data)  # holds no database session while the agents work


def submit_review(ctx: AppContext, claim_number: str, review: ReviewInput) -> None:
    """Resume a paused claim with a reviewer's answer. Raises ValueError if it does
    not fit (not waiting for review, nothing to accept, amount too high...)."""
    if not ctx.graph.awaiting_review(claim_number):
        raise ValueError("this claim is not waiting for a review")
    ctx.graph.resume(claim_number, review)


# ------------------------------------------------------------------ read models
def _ai(
    claim: Claim,
) -> tuple[ClaimDecision | None, PolicyAssessment | None, FraudAssessment | None]:
    r = claim.ai_result or {}
    return (
        ClaimDecision.model_validate(r["decision"]) if r.get("decision") else None,
        PolicyAssessment.model_validate(r["policy"]) if r.get("policy") else None,
        FraudAssessment.model_validate(r["fraud"]) if r.get("fraud") else None,
    )


def summary(claim: Claim) -> ClaimSummary:
    return ClaimSummary.model_validate(
        {
            **{
                k: getattr(claim, k)
                for k in (
                    "claim_number",
                    "status",
                    "member_id",
                    "claimed_amount",
                    "submitted_at",
                    "sla_due_at",
                    "ai_decision",
                    "ai_payable_amount",
                    "ai_confidence",
                    "route",
                    "risk_score",
                    "final_decision",
                    "final_payable_amount",
                    "llm_calls",
                    "cost_inr",
                )
            },
            "policy_number": claim.policy.policy_number,
        }
    )


def queue_item(claim: Claim, now: datetime) -> QueueItem:
    decision, _, _ = _ai(claim)
    return QueueItem.model_validate(
        {
            **summary(claim).model_dump(),
            "route_reasons": list(decision.route_reasons) if decision else [],
            "sla_breached": bool(claim.sla_due_at and claim.sla_due_at < now),
        }
    )


def _documents(session: Session, claim: Claim) -> list[DocumentOut]:
    docs = session.scalars(
        select(Document).where(Document.claim_id == claim.id).order_by(Document.uploaded_at)
    ).all()
    return [
        DocumentOut(
            id=d.id,
            file_name=d.original_filename,
            document_type=d.document_type,
            mime_type=d.mime_type,
            page_count=d.page_count,
        )
        for d in docs
    ]


def detail(ctx: AppContext, session: Session, claim: Claim) -> ClaimDetail:
    decision, policy, fraud = _ai(claim)
    fields = session.scalars(
        select(ExtractedField)
        .where(ExtractedField.claim_id == claim.id)
        .order_by(ExtractedField.field_path)
    ).all()
    steps = session.scalars(
        select(AgentStep)
        .where(AgentStep.claim_id == claim.id)
        .order_by(AgentStep.started_at, AgentStep.sequence)
    ).all()
    reviews = session.scalars(
        select(ReviewAction)
        .where(ReviewAction.claim_id == claim.id)
        .order_by(ReviewAction.created_at)
    ).all()
    return ClaimDetail.model_validate(
        {
            **summary(claim).model_dump(),
            "awaiting_review": claim.status is ClaimStatus.IN_REVIEW
            and ctx.graph.awaiting_review(claim.claim_number),
            "documents": _documents(session, claim),
            "fields": [
                FieldOut(
                    document_id=f.document_id,
                    path=f.field_path,
                    value=str(f.value.get("value", "")),
                    confidence=f.confidence,
                    band=str(f.value.get("band", "")),
                    bbox=BoundingBox.model_validate(f.bbox) if f.bbox else None,
                    corrected_value=(f.corrected_value or {}).get("value"),
                )
                for f in fields
            ],
            "decision": decision,
            "policy": policy,
            "fraud": fraud,
            "steps": [step_out(s) for s in steps],
            "reviews": [ReviewOut.model_validate(r) for r in reviews],
        }
    )


def step_out(s: AgentStep) -> StepOut:
    return StepOut(
        id=s.id,
        run_id=s.run_id,
        sequence=s.sequence,
        node=s.node,
        status=s.status,
        started_at=s.started_at,
        latency_ms=s.latency_ms,
        input_tokens=s.input_tokens,
        output_tokens=s.output_tokens,
        cost_inr=s.cost_inr,
        model=s.model,
        prompt_version=s.prompt_version,
        summary=s.output,
        error=s.error,
    )


FINAL = {ClaimStatus.APPROVED, ClaimStatus.PARTIALLY_APPROVED, ClaimStatus.REJECTED}


def claimant_view(session: Session, claim: Claim) -> ClaimantClaim:
    decision, _, _ = _ai(claim)
    decided = claim.status in FINAL
    if claim.status in OPEN_STATUSES:
        message = "We have received your documents and are checking them."
    elif claim.status is ClaimStatus.INFO_REQUESTED:
        note = session.scalars(
            select(ReviewAction.note)
            .where(ReviewAction.claim_id == claim.id)
            .order_by(ReviewAction.created_at.desc())
        ).first()
        message = "We need more information to process your claim." + (f" {note}" if note else "")
    elif not decided or decision is None:
        message = "Your claim is being reviewed by our claims team. We will contact you."
    elif (claim.final_decision, claim.final_payable_amount) == (
        decision.decision,
        decision.payable_amount,
    ) and decision.explanation:
        message = decision.explanation.claimant_message
        if decision.route and decision.route.value == "human_review":
            # the held-for-review message was written before the decision; restate it
            message = template_explanation(decision, held_for_review=False).claimant_message
    else:
        paid = claim.final_payable_amount or Decimal("0")
        message = (
            f"Your claim has been {claim.status.value.replace('_', ' ')}. "
            f"Amount payable: Rs {format_inr(paid)}."
        )
    return ClaimantClaim(
        claim_number=claim.claim_number,
        status=claim.status,
        submitted_at=claim.submitted_at,
        claimed_amount=claim.claimed_amount,
        payable_amount=claim.final_payable_amount if decided else None,
        message=message,
        documents=_documents(session, claim),
    )


def sla_due(now: datetime, hours: int) -> datetime:
    return now + timedelta(hours=hours)
