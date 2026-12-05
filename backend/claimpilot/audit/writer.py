"""Write and verify the immutable audit log.

The hash chain itself is computed by a database trigger (see the initial
migration) so concurrent writers cannot fork it. This module only inserts
events and asks the database to verify the chain.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from claimpilot.db.models import ActorType, AuditLog


@dataclass(frozen=True, slots=True)
class AuditEvent:
    actor_type: ActorType
    actor_id: str
    event_type: str
    payload: dict[str, Any]
    claim_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class ChainVerification:
    ok: bool
    rows_checked: int
    first_bad_id: int | None


def record(session: Session, event: AuditEvent) -> AuditLog:
    """Append one event. The trigger fills prev_hash/row_hash on insert."""
    row = AuditLog(
        claim_id=event.claim_id,
        actor_type=event.actor_type,
        actor_id=event.actor_id,
        event_type=event.event_type,
        payload=event.payload,
    )
    session.add(row)
    session.flush()
    session.refresh(row)
    return row


def timeline(session: Session, claim_id: uuid.UUID) -> list[AuditLog]:
    stmt = select(AuditLog).where(AuditLog.claim_id == claim_id).order_by(AuditLog.id)
    return list(session.scalars(stmt))


def verify_chain(session: Session) -> ChainVerification:
    """Recompute every hash in the database and report the first mismatch."""
    result = session.execute(
        text("SELECT ok, rows_checked, first_bad_id FROM audit_verify_chain()")
    )
    ok, rows, bad = result.one()
    return ChainVerification(ok=bool(ok), rows_checked=int(rows), first_bad_id=bad)
