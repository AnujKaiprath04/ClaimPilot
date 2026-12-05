"""The audit log must be append-only and tamper-evident."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from claimpilot.audit import AuditEvent, record, timeline, verify_chain
from claimpilot.db import ActorType, Claim, PolicyRecord

pytestmark = pytest.mark.db


def _event(i: int, claim_id: uuid.UUID | None = None) -> AuditEvent:
    return AuditEvent(
        actor_type=ActorType.AGENT,
        actor_id="extract_agent@v1",
        event_type="step.completed",
        payload={"step": i, "fields": 12, "nested": {"b": 2, "a": 1}},
        claim_id=claim_id,
    )


def _claim(session: Session) -> Claim:
    policy = PolicyRecord(
        policy_number=f"AS/TST/{uuid.uuid4().hex[:10]}",
        product_code="AROGYA_SANJEEVANI",
        insurer_name="Test",
        holder_name="Test",
        sum_insured=Decimal("300000"),
        inception_date=date(2024, 1, 1),
        period_start=date(2025, 1, 1),
        period_end=date(2025, 12, 31),
        terms={},
        members={"members": []},
    )
    claim = Claim(
        claim_number=f"CLM-{uuid.uuid4().hex[:8]}",
        policy=policy,
        member_id="M1-01",
        claimed_amount=Decimal("12345.00"),
    )
    session.add(claim)
    session.flush()
    return claim


def test_insert_builds_a_hash_chain(db_session: Session) -> None:
    last = db_session.execute(text("SELECT id, row_hash FROM audit_log ORDER BY id DESC LIMIT 1"))
    previous = last.first()  # other test modules may have written events already
    first = record(db_session, _event(1))
    second = record(db_session, _event(2))
    assert second.id == first.id + 1
    if previous is None:
        assert first.id == 1 and first.prev_hash == "0" * 64  # genesis row
    else:
        assert first.id == previous.id + 1 and first.prev_hash == previous.row_hash
    assert second.prev_hash == first.row_hash
    assert len(second.row_hash) == 64 and second.row_hash != first.row_hash
    result = verify_chain(db_session)
    assert result.ok and result.rows_checked >= 2


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE audit_log SET actor_id = 'someone-else'",
        "DELETE FROM audit_log",
        "TRUNCATE audit_log",
    ],
)
def test_mutation_is_blocked(db_session: Session, statement: str) -> None:
    record(db_session, _event(1))
    db_session.flush()
    with pytest.raises(DBAPIError, match="append-only"), db_session.begin_nested():
        db_session.execute(text(statement))


def test_tampering_is_detected(db_session: Session) -> None:
    """Even an admin who disables the guard trigger cannot edit a row unnoticed."""
    first = record(db_session, _event(1))
    record(db_session, _event(2))
    db_session.execute(text("ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_update_delete"))
    db_session.execute(
        text("UPDATE audit_log SET payload = '{\"step\": 999}' WHERE id = :id"), {"id": first.id}
    )
    result = verify_chain(db_session)
    assert not result.ok
    assert result.first_bad_id == first.id


def test_timeline_returns_claim_events_in_order(db_session: Session) -> None:
    claim = _claim(db_session)
    for i in range(3):
        record(db_session, _event(i, claim.id))
    record(db_session, _event(99))  # unrelated event
    events = timeline(db_session, claim.id)
    assert [e.payload["step"] for e in events] == [0, 1, 2]


def test_claim_with_audit_history_cannot_be_deleted(db_session: Session) -> None:
    claim = _claim(db_session)
    record(db_session, _event(1, claim.id))
    with pytest.raises(DBAPIError), db_session.begin_nested():
        db_session.delete(claim)
        db_session.flush()
