"""The graph against Postgres: checkpoints survive a restart, steps and outcomes are recorded."""

from __future__ import annotations

import uuid
from contextlib import nullcontext
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from claimgen.dataset import load_claims
from claimpilot.agents.decision.models import ReviewAction, ReviewInput
from claimpilot.audit import timeline, verify_chain
from claimpilot.config import Settings
from claimpilot.db import Claim, PolicyRecord
from claimpilot.db.models import AgentStep, User, UserRole
from claimpilot.db.models import ReviewAction as ReviewRow
from claimpilot.domain import ClaimStatus, Decision, Route, SyntheticClaim
from claimpilot.evaluation.pipeline import Oracle, claim_input
from claimpilot.graph.factory import build_services, postgres_checkpointer
from claimpilot.graph.pipeline import ClaimGraph
from claimpilot.graph.recorder import DbRecorder
from claimpilot.llm import FakeProvider, LLMClient
from claimpilot.rag.embed import default_embedder
from claimpilot.rag.retriever import Retriever
from claimpilot.rag.wording import load_wording

pytestmark = pytest.mark.db


@pytest.fixture(scope="module")
def checkpoint_tables(migrated_engine: object, db_url: str) -> None:
    """Create the checkpoint tables before any test transaction is open: their
    setup builds indexes CONCURRENTLY, which waits for open transactions."""
    postgres_checkpointer(db_url)


def _db_claim(session: Session, c: SyntheticClaim) -> Claim:
    p = c.policy
    row = Claim(
        claim_number=c.claim_id,
        policy=PolicyRecord(
            policy_number=f"{p.policy_number}-{uuid.uuid4().hex[:6]}",
            product_code="AROGYA_SANJEEVANI",
            insurer_name=p.insurer_name,
            holder_name="holder",
            sum_insured=p.sum_insured,
            inception_date=p.inception_date,
            period_start=p.period_start,
            period_end=p.period_end,
            terms={},
            members={},
        ),
        member_id=c.member_id,
        claimed_amount=c.documents.claim_form.claimed_amount,
    )
    session.add(row)
    session.flush()
    return row


def _status(row: Claim) -> ClaimStatus:
    return row.status


def _graph(db_url: str, session: Session) -> tuple[ClaimGraph, Oracle]:
    oracle = Oracle()
    llm = LLMClient()
    llm.register(FakeProvider(name="oracle", responder=oracle))
    settings = Settings.model_validate(
        {"cheap_model": "oracle:text", "reasoning_model": "oracle:vision"}
    )
    services = build_services(
        settings,
        llm=llm,
        retriever=Retriever.in_memory(load_wording(), default_embedder()),
        recorder=DbRecorder(lambda: nullcontext(session)),
    )
    return ClaimGraph(services, postgres_checkpointer(db_url)), oracle


def test_paused_claim_survives_restart_and_is_recorded(
    checkpoint_tables: None, db_session: Session, db_url: str, digital_dataset: Path
) -> None:
    claims = load_claims(digital_dataset / "claims.jsonl")
    held = next(c for c in claims if c.label.scenario == "ped_waiting")
    auto = next(c for c in claims if c.label.scenario == "room_rent_excess")
    # unique ids so reruns never resume an old checkpoint
    held = held.model_copy(update={"claim_id": f"T-{uuid.uuid4().hex[:10]}"})
    auto = auto.model_copy(update={"claim_id": f"T-{uuid.uuid4().hex[:10]}"})
    held_row, auto_row = _db_claim(db_session, held), _db_claim(db_session, auto)
    reviewer = User(
        email=f"r{uuid.uuid4().hex[:6]}@example.com",
        full_name="Reviewer",
        role=UserRole.REVIEWER,
        password_hash="x",
    )
    db_session.add(reviewer)
    db_session.flush()

    graph, oracle = _graph(db_url, db_session)
    oracle.set(auto)
    done = graph.start(claim_input(auto, digital_dataset))
    oracle.set(held)
    paused = graph.start(claim_input(held, digital_dataset))
    assert paused["decision"].route is Route.HUMAN_REVIEW

    db_session.refresh(auto_row)
    if done["decision"].route is Route.AUTO_APPROVE:
        assert auto_row.status is ClaimStatus.PARTIALLY_APPROVED
        assert auto_row.final_decision is Decision.PARTIAL
    db_session.refresh(held_row)
    assert held_row.status is ClaimStatus.IN_REVIEW
    assert held_row.ai_decision is Decision.REJECT and held_row.route is Route.HUMAN_REVIEW
    assert held_row.llm_calls == paused["usage"].calls

    # a new process: fresh graph objects, same database
    restarted, _ = _graph(db_url, db_session)
    assert restarted.awaiting_review(held.claim_id)
    final = restarted.resume(
        held.claim_id, ReviewInput(reviewer_id=str(reviewer.id), action=ReviewAction.ACCEPT)
    )
    assert final["outcome"].decision is Decision.REJECT

    db_session.refresh(held_row)
    assert _status(held_row) is ClaimStatus.REJECTED
    steps = db_session.scalars(
        select(AgentStep).where(AgentStep.claim_id == held_row.id).order_by(AgentStep.sequence)
    ).all()
    nodes = [s.node for s in steps]
    assert nodes[0] == "extract" and nodes[-1] == "finalize"
    assert {"policy", "fraud", "decide", "explain"} <= set(nodes)
    review = db_session.scalars(select(ReviewRow).where(ReviewRow.claim_id == held_row.id)).one()
    assert review.reviewer_id == reviewer.id and not review.is_override
    events = [e.event_type for e in timeline(db_session, held_row.id)]
    assert events == ["claim.decided", "claim.finalized"]
    assert verify_chain(db_session).ok
