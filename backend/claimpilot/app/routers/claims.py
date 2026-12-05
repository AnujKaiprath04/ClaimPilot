"""Claim submission and reading: claimants see their own, staff see all."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form, HTTPException, Query, UploadFile, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from fastapi.sse import EventSourceResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from claimpilot.app import jobs, service
from claimpilot.app.context import STAFF_ROLES, Claimant, Ctx, CurrentUser, DbSession, Staff
from claimpilot.app.schemas import (
    ClaimantClaim,
    ClaimCreated,
    ClaimDetail,
    ClaimEvent,
    ClaimSummary,
    ErrorOut,
)
from claimpilot.app.storage import (
    UploadRejectedError,
    check_upload,
    page_count,
    preview_png,
    sha256,
)
from claimpilot.audit import AuditEvent, record
from claimpilot.db.models import (
    ActorType,
    AgentStep,
    AuditLog,
    Claim,
    Document,
    PolicyRecord,
    User,
)
from claimpilot.domain import ClaimStatus, Route

router = APIRouter(tags=["claims"])
POLL_SECONDS = 0.5
STREAM_LIMIT_SECONDS = 600
NOT_FOUND: dict[int | str, dict[str, Any]] = {404: {"model": ErrorOut}}


def _visible(session: Session, user: User, claim_number: str) -> Claim:
    """The claim, if this user may see it; 404 otherwise (never reveal that it exists)."""
    claim = service.get_claim(session, claim_number)
    if claim is None or (user.role not in STAFF_ROLES and claim.claimant_user_id != user.id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "claim not found")
    return claim


@router.post(
    "/claims",
    status_code=status.HTTP_202_ACCEPTED,
    responses={400: {"model": ErrorOut}, 404: {"model": ErrorOut}, 429: {"model": ErrorOut}},
)
async def submit_claim(
    ctx: Ctx,
    session: DbSession,
    user: Claimant,
    *,
    policy_number: Annotated[str, Form(min_length=6, max_length=40)],
    member_id: Annotated[str, Form(min_length=3, max_length=40)],
    files: list[UploadFile],
) -> ClaimCreated:
    """Upload a claim's documents (claim form, hospital bill, discharge summary, in any
    order). Processing starts in the background; follow it on `/claims/{n}/events`."""
    s = ctx.settings
    if ctx.upload_limiter is not None:
        ctx.upload_limiter.hit(f"user:{user.id}")
    if not 1 <= len(files) <= s.max_files_per_claim:
        raise HTTPException(400, f"upload between 1 and {s.max_files_per_claim} files")
    policy = session.scalars(
        select(PolicyRecord).where(PolicyRecord.policy_number == policy_number.strip())
    ).one_or_none()
    members = {m["member_id"] for m in (policy.members["members"] if policy else [])}
    # Not your policy and no such policy look the same, so policy numbers cannot be probed.
    if policy is None or policy.owner_user_id != user.id or member_id.strip() not in members:
        raise HTTPException(404, "no such policy and member")
    uploads = []
    for f in files:
        data = await f.read(s.max_upload_mb * 1_000_000 + 1)
        try:
            ext, mime = check_upload(f.filename or "upload", data, s.max_upload_mb * 1_000_000)
        except UploadRejectedError as e:
            raise HTTPException(400, str(e)) from e
        uploads.append((f.filename or f"upload{ext}", ext, mime, data))
    hashes = [sha256(d) for *_, d in uploads]
    if len(set(hashes)) != len(hashes):
        raise HTTPException(400, "the same file was uploaded twice")

    claim = Claim(
        claim_number=service.new_claim_number(),
        policy=policy,
        claimant_user_id=user.id,
        member_id=member_id.strip(),
        claimed_amount=0,
        status=ClaimStatus.SUBMITTED,
    )
    session.add(claim)
    session.flush()
    for (name, ext, mime, data), sha in zip(uploads, hashes, strict=True):
        doc_id = uuid.uuid4()
        uri = ctx.store.save(claim.claim_number, doc_id, ext, data)
        session.add(
            Document(
                id=doc_id,
                claim_id=claim.id,
                storage_uri=uri,
                original_filename=Path(name).name[:255],
                mime_type=mime,
                sha256=sha,
                page_count=page_count(ext, data),
            )
        )
    record(
        session,
        AuditEvent(
            actor_type=ActorType.HUMAN,
            actor_id=str(user.id),
            event_type="claim.submitted",
            claim_id=claim.id,
            payload={"documents": len(uploads), "sha256": hashes},
        ),
    )
    jobs.enqueue(session, claim, s.job_max_attempts)
    session.commit()
    ctx.kick()
    return ClaimCreated(
        claim_number=claim.claim_number, status=claim.status, documents=len(uploads)
    )


@router.get("/my/claims")
def my_claims(session: DbSession, user: CurrentUser) -> list[ClaimantClaim]:
    claims = session.scalars(
        select(Claim).where(Claim.claimant_user_id == user.id).order_by(Claim.submitted_at.desc())
    ).all()
    return [service.claimant_view(session, c) for c in claims]


@router.get("/my/claims/{claim_number}", responses=NOT_FOUND)
def my_claim(claim_number: str, session: DbSession, user: CurrentUser) -> ClaimantClaim:
    claim = service.get_claim(session, claim_number)
    if claim is None or claim.claimant_user_id != user.id:
        raise HTTPException(404, "claim not found")
    return service.claimant_view(session, claim)


@router.get("/claims")
def list_claims(
    session: DbSession,
    _: Staff,
    status_: Annotated[ClaimStatus | None, Query(alias="status")] = None,
    route: Route | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[ClaimSummary]:
    q = select(Claim).order_by(Claim.submitted_at.desc()).limit(limit).offset(offset)
    if status_ is not None:
        q = q.where(Claim.status == status_)
    if route is not None:
        q = q.where(Claim.route == route)
    return [service.summary(c) for c in session.scalars(q)]


@router.get("/claims/{claim_number}", responses=NOT_FOUND)
def get_claim(claim_number: str, ctx: Ctx, session: DbSession, _: Staff) -> ClaimDetail:
    claim = service.get_claim(session, claim_number)
    if claim is None:
        raise HTTPException(404, "claim not found")
    return service.detail(ctx, session, claim)


@router.get(
    "/claims/{claim_number}/documents/{document_id}",
    response_class=Response,
    responses={**NOT_FOUND, 200: {"content": {"application/octet-stream": {}}}},
)
def get_document(
    claim_number: str, document_id: uuid.UUID, ctx: Ctx, session: DbSession, user: CurrentUser
) -> Response:
    claim = _visible(session, user, claim_number)
    doc = session.get(Document, document_id)
    if doc is None or doc.claim_id != claim.id:
        raise HTTPException(404, "document not found")
    return Response(
        ctx.store.read(doc.storage_uri),
        media_type=doc.mime_type,
        headers={"Content-Disposition": _attachment(doc.original_filename)},
    )


@router.get(
    "/claims/{claim_number}/documents/{document_id}/preview",
    response_class=Response,
    responses={**NOT_FOUND, 200: {"content": {"image/png": {}}}},
)
def get_document_preview(  # noqa: PLR0917 - FastAPI dependencies
    claim_number: str,
    document_id: uuid.UUID,
    ctx: Ctx,
    session: DbSession,
    user: CurrentUser,
    page: Annotated[int, Query(ge=0, description="Zero-based page index")] = 0,
) -> Response:
    """One page of the document as a PNG. Field boxes are normalised to [0, 1], so the
    viewer can draw them over this image at any size."""
    claim = _visible(session, user, claim_number)
    doc = session.get(Document, document_id)
    if doc is None or doc.claim_id != claim.id:
        raise HTTPException(404, "document not found")
    try:
        png = preview_png(ctx.store.read(doc.storage_uri), doc.mime_type, page)
    except IndexError:
        raise HTTPException(404, "page not found") from None
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})


def _attachment(file_name: str) -> str:
    """Content-Disposition for a user-supplied name (RFC 5987, no header injection)."""
    from urllib.parse import quote  # noqa: PLC0415

    return f"attachment; filename*=UTF-8''{quote(file_name, safe='')}"


def _poll(
    ctx: Ctx, claim_number: str, seen: set[uuid.UUID], user: User
) -> tuple[ClaimStatus, list[AgentStep], str | None]:
    with ctx.session() as s:
        claim = _visible(s, user, claim_number)
        steps = s.scalars(
            select(AgentStep)
            .where(AgentStep.claim_id == claim.id)
            .order_by(AgentStep.started_at, AgentStep.sequence)
        ).all()
        new = [st for st in steps if st.id not in seen]
        for st in new:
            s.expunge(st)
        failed = None
        if claim.status in service.OPEN_STATUSES:
            failed = s.scalar(
                select(AuditLog.id).where(
                    AuditLog.claim_id == claim.id, AuditLog.event_type == "claim.processing_failed"
                )
            )
        return claim.status, new, ("processing failed" if failed else None)


def visible_claim(claim_number: str, session: DbSession, user: CurrentUser) -> str:
    """Dependency: checks access before a stream starts (a generator cannot 404 later)."""
    _visible(session, user, claim_number)
    return claim_number


@router.get(
    "/claims/{claim_number}/events", response_class=EventSourceResponse, responses=NOT_FOUND
)
async def claim_events(
    claim_number: Annotated[str, Depends(visible_claim)], ctx: Ctx, user: CurrentUser
) -> AsyncIterator[ClaimEvent]:
    """Live progress as server-sent events: one `step` event per finished graph step,
    then a final `status` event when the claim is decided or waits for a reviewer.
    Earlier steps are replayed first, so connecting late loses nothing."""
    seen: set[uuid.UUID] = set()
    started = datetime.now(UTC)
    while (datetime.now(UTC) - started).total_seconds() < STREAM_LIMIT_SECONDS:
        claim_status, new, error = await run_in_threadpool(_poll, ctx, claim_number, seen, user)
        for st in new:
            seen.add(st.id)
            yield ClaimEvent(
                kind="step",
                claim_number=claim_number,
                status=claim_status,
                step=service.step_out(st),
            )
        if claim_status not in service.OPEN_STATUSES or error:
            yield ClaimEvent(
                kind="status",
                claim_number=claim_number,
                status=claim_status,
                final=True,
                error=error,
            )
            return
        await asyncio.sleep(POLL_SECONDS)
