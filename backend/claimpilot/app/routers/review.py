"""The reviewer's work: the queue, and answering a paused claim."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import ValidationError
from sqlalchemy import nulls_last, select

from claimpilot.agents.decision.models import ReviewInput
from claimpilot.app import service
from claimpilot.app.context import Ctx, DbSession, Staff
from claimpilot.app.schemas import ClaimDetail, ErrorOut, QueueItem, ReviewRequest
from claimpilot.db.models import Claim
from claimpilot.domain import ClaimStatus

router = APIRouter(tags=["review"])


@router.get("/review-queue")
def review_queue(session: DbSession, _: Staff) -> list[QueueItem]:
    """Claims waiting for a person, most urgent (earliest SLA) first."""
    claims = session.scalars(
        select(Claim)
        .where(Claim.status == ClaimStatus.IN_REVIEW)
        .order_by(nulls_last(Claim.sla_due_at.asc()))
    ).all()
    now = datetime.now(UTC)
    return [service.queue_item(c, now) for c in claims]


@router.post(
    "/claims/{claim_number}/review",
    responses={404: {"model": ErrorOut}, 409: {"model": ErrorOut}, 422: {"model": ErrorOut}},
)
async def review_claim(
    claim_number: str, body: ReviewRequest, ctx: Ctx, session: DbSession, user: Staff
) -> ClaimDetail:
    """Accept the AI recommendation, override it (decision, amount, reason code and a
    note), or ask the claimant for more information. The claim's graph resumes."""
    claim = service.get_claim(session, claim_number)
    if claim is None:
        raise HTTPException(404, "claim not found")
    try:
        review = ReviewInput(reviewer_id=str(user.id), **body.model_dump())
    except ValidationError as e:
        raise HTTPException(422, "; ".join(err["msg"] for err in e.errors())) from e
    try:
        await run_in_threadpool(service.submit_review, ctx, claim_number, review)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e
    session.expire_all()
    claim = service.get_claim(session, claim_number)
    assert claim is not None  # noqa: S101 - it existed a moment ago and claims are never deleted
    return service.detail(ctx, session, claim)
