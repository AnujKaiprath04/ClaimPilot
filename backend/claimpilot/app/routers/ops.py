"""Operations: summary numbers for the dashboard, and the audit trail."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException
from sqlalchemy import func, select

from claimpilot.app import service
from claimpilot.app.context import DbSession, Staff
from claimpilot.app.schemas import AuditEntry, AuditTrail, ErrorOut, OpsSummary
from claimpilot.audit import timeline, verify_chain
from claimpilot.db.models import AgentStep, Claim, ReviewAction
from claimpilot.domain import ClaimStatus, Route

router = APIRouter(tags=["ops"])


@router.get("/ops/summary")
def ops_summary(session: DbSession, _: Staff) -> OpsSummary:
    by_status: dict[ClaimStatus, int] = dict(
        session.execute(select(Claim.status, func.count()).group_by(Claim.status)).all()
    )
    by_route: dict[Route | None, int] = dict(
        session.execute(
            select(Claim.route, func.count()).where(Claim.route.is_not(None)).group_by(Claim.route)
        ).all()
    )
    total = sum(by_status.values())
    routed = sum(by_route.values())
    auto = by_route.get(Route.AUTO_APPROVE, 0) + by_route.get(Route.AUTO_REJECT, 0)
    reviews, overrides = session.execute(
        select(func.count(), func.count().filter(ReviewAction.is_override))
    ).one()
    avg_cost, avg_calls = session.execute(
        select(func.avg(Claim.cost_inr), func.avg(Claim.llm_calls)).where(Claim.route.is_not(None))
    ).one()
    per_run = (
        select(func.sum(AgentStep.latency_ms).label("ms")).group_by(AgentStep.run_id).subquery()
    )
    avg_ms = session.scalar(select(func.avg(per_run.c.ms)))
    now = datetime.now(UTC)
    breached = (
        session.scalar(
            select(func.count()).where(
                Claim.status == ClaimStatus.IN_REVIEW, Claim.sla_due_at < now
            )
        )
        or 0
    )
    return OpsSummary(
        claims=total,
        by_status={k.value: v for k, v in by_status.items()},
        by_route={k.value: v for k, v in by_route.items() if k is not None},
        straight_through_rate=round(auto / routed, 4) if routed else None,
        awaiting_review=by_status.get(ClaimStatus.IN_REVIEW, 0),
        sla_breached=breached,
        override_rate=round(overrides / reviews, 4) if reviews else None,
        avg_cost_inr=round(avg_cost, 4) if avg_cost is not None else None,
        avg_llm_calls=round(float(avg_calls), 2) if avg_calls is not None else None,
        avg_processing_ms=round(float(avg_ms), 1) if avg_ms is not None else None,
    )


@router.get("/claims/{claim_number}/audit", responses={404: {"model": ErrorOut}})
def claim_audit(claim_number: str, session: DbSession, _: Staff) -> AuditTrail:
    claim = service.get_claim(session, claim_number)
    if claim is None:
        raise HTTPException(404, "claim not found")
    return AuditTrail(
        claim_number=claim_number,
        entries=[AuditEntry.model_validate(e) for e in timeline(session, claim.id)],
        chain_intact=verify_chain(session).ok,
    )
