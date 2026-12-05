"""SQLAlchemy 2.0 ORM models.

One Postgres database holds app data, the audit log and (from Phase 3) policy
clause embeddings via pgvector.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    Enum,
    FetchedValue,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from claimpilot.domain.claim import ClaimStatus, Decision, Route
from claimpilot.domain.common import DocumentType

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

Json = dict[str, Any]


class UserRole(StrEnum):
    CLAIMANT = "claimant"
    REVIEWER = "reviewer"
    ADMIN = "admin"


class ReviewActionType(StrEnum):
    APPROVE = "approve"
    PARTIAL = "partial"
    REJECT = "reject"
    REQUEST_INFO = "request_info"
    ESCALATE = "escalate"


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class StepStatus(StrEnum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    ESCALATED = "escalated"


class ActorType(StrEnum):
    AGENT = "agent"
    HUMAN = "human"
    SYSTEM = "system"


def _enum(e: type[StrEnum], name: str) -> Enum:
    return Enum(e, name=name, values_callable=lambda cls: [m.value for m in cls])


def _money() -> Numeric[Decimal]:
    return Numeric(12, 2, asdecimal=True)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    type_annotation_map = {Json: JSONB}  # noqa: RUF012


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )


class User(TimestampMixin, Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = _uuid_pk()
    email: Mapped[str] = mapped_column(String(320), unique=True)
    full_name: Mapped[str] = mapped_column(String(200))
    role: Mapped[UserRole] = mapped_column(_enum(UserRole, "user_role"))
    password_hash: Mapped[str] = mapped_column(String(255))
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")


class PolicyRecord(TimestampMixin, Base):
    __tablename__ = "policies"

    id: Mapped[uuid.UUID] = _uuid_pk()
    policy_number: Mapped[str] = mapped_column(String(40), unique=True)
    product_code: Mapped[str] = mapped_column(String(40))
    insurer_name: Mapped[str] = mapped_column(String(200))
    holder_name: Mapped[str] = mapped_column(String(200))
    holder_phone: Mapped[str] = mapped_column(String(30), server_default="")
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    """The claimant account that holds this policy; only they can claim on it."""
    sum_insured: Mapped[Decimal] = mapped_column(_money())
    inception_date: Mapped[date] = mapped_column(Date)
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    terms: Mapped[Json]
    members: Mapped[Json]

    claims: Mapped[list[Claim]] = relationship(back_populates="policy")

    __table_args__ = (CheckConstraint("period_end > period_start", name="period_valid"),)


class Claim(TimestampMixin, Base):
    __tablename__ = "claims"

    id: Mapped[uuid.UUID] = _uuid_pk()
    claim_number: Mapped[str] = mapped_column(String(40), unique=True)
    policy_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("policies.id", ondelete="RESTRICT"))
    claimant_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    member_id: Mapped[str] = mapped_column(String(40))
    status: Mapped[ClaimStatus] = mapped_column(
        _enum(ClaimStatus, "claim_status"), server_default=ClaimStatus.SUBMITTED.value
    )
    claimed_amount: Mapped[Decimal] = mapped_column(_money())
    submitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    sla_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # AI outcome (written by the graph in Phase 5)
    ai_decision: Mapped[Decision | None] = mapped_column(_enum(Decision, "decision"))
    ai_confidence: Mapped[float | None] = mapped_column(Float)
    ai_payable_amount: Mapped[Decimal | None] = mapped_column(_money())
    route: Mapped[Route | None] = mapped_column(_enum(Route, "route"))
    risk_score: Mapped[float | None] = mapped_column(Float)
    ai_result: Mapped[Json | None] = mapped_column(
        comment="Recommendation, policy findings and fraud assessment, as the reviewer sees them"
    )

    # Final outcome (AI auto-resolution or human reviewer)
    final_decision: Mapped[Decision | None] = mapped_column(_enum(Decision, "decision"))
    final_payable_amount: Mapped[Decimal | None] = mapped_column(_money())

    # Budget accounting
    llm_calls: Mapped[int] = mapped_column(Integer, server_default="0")
    tokens_used: Mapped[int] = mapped_column(Integer, server_default="0")
    cost_inr: Mapped[Decimal] = mapped_column(Numeric(10, 4), server_default="0")

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    policy: Mapped[PolicyRecord] = relationship(back_populates="claims")
    documents: Mapped[list[Document]] = relationship(back_populates="claim")

    __table_args__ = (
        Index("ix_claims_status_sla", "status", "sla_due_at"),
        CheckConstraint("ai_confidence IS NULL OR ai_confidence BETWEEN 0 AND 1", name="conf_0_1"),
        CheckConstraint("risk_score IS NULL OR risk_score BETWEEN 0 AND 1", name="risk_0_1"),
    )


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[uuid.UUID] = _uuid_pk()
    claim_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("claims.id", ondelete="CASCADE"))
    document_type: Mapped[DocumentType | None] = mapped_column(
        _enum(DocumentType, "document_type"), comment="NULL until classified"
    )
    storage_uri: Mapped[str] = mapped_column(Text)
    original_filename: Mapped[str] = mapped_column(String(255))
    mime_type: Mapped[str] = mapped_column(String(100))
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    page_count: Mapped[int] = mapped_column(Integer)
    quality: Mapped[Json | None] = mapped_column(comment="Upload quality check result")
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    claim: Mapped[Claim] = relationship(back_populates="documents")

    __table_args__ = (UniqueConstraint("claim_id", "sha256", name="claim_sha256"),)


class ExtractedField(Base):
    __tablename__ = "extracted_fields"

    id: Mapped[uuid.UUID] = _uuid_pk()
    claim_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("claims.id", ondelete="CASCADE"), index=True
    )
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    field_path: Mapped[str] = mapped_column(String(200))
    value: Mapped[Json]
    confidence: Mapped[float] = mapped_column(Float)
    bbox: Mapped[Json | None]
    extractor_version: Mapped[str] = mapped_column(String(60))
    corrected_value: Mapped[Json | None]
    corrected_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    corrected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        UniqueConstraint("claim_id", "field_path", "extractor_version", name="claim_field_ver"),
        CheckConstraint("confidence BETWEEN 0 AND 1", name="conf_0_1"),
    )


class AgentStep(Base):
    """One node execution in the claim graph: inputs, outputs, cost, latency."""

    __tablename__ = "agent_steps"

    id: Mapped[uuid.UUID] = _uuid_pk()
    claim_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("claims.id", ondelete="CASCADE"))
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    sequence: Mapped[int] = mapped_column(Integer)
    node: Mapped[str] = mapped_column(String(60))
    status: Mapped[StepStatus] = mapped_column(_enum(StepStatus, "step_status"))
    input: Mapped[Json]
    output: Mapped[Json | None]
    error: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(String(300), comment="Comma-separated if several")
    prompt_version: Mapped[str | None] = mapped_column(
        String(300), comment="Comma-separated prompt ids used by the step"
    )
    input_tokens: Mapped[int] = mapped_column(Integer, server_default="0")
    output_tokens: Mapped[int] = mapped_column(Integer, server_default="0")
    cost_inr: Mapped[Decimal] = mapped_column(Numeric(10, 4), server_default="0")
    latency_ms: Mapped[int] = mapped_column(Integer)
    trace_id: Mapped[str | None] = mapped_column(String(100))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("run_id", "sequence", name="run_seq"),
        Index("ix_agent_steps_claim", "claim_id", "started_at"),
    )


class ReviewAction(Base):
    __tablename__ = "review_actions"

    id: Mapped[uuid.UUID] = _uuid_pk()
    claim_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("claims.id", ondelete="RESTRICT"), index=True
    )
    reviewer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    action: Mapped[ReviewActionType] = mapped_column(_enum(ReviewActionType, "review_action"))
    ai_recommendation: Mapped[Decision | None] = mapped_column(_enum(Decision, "decision"))
    is_override: Mapped[bool] = mapped_column(Boolean)
    override_reason_code: Mapped[str | None] = mapped_column(String(60))
    note: Mapped[str | None] = mapped_column(Text)
    payable_amount: Mapped[Decimal | None] = mapped_column(_money())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        CheckConstraint(
            "NOT is_override OR override_reason_code IS NOT NULL", name="override_needs_reason"
        ),
    )


class PolicyClause(Base):
    """A clause of the policy wording, with its embedding and full-text vector."""

    __tablename__ = "policy_clauses"

    id: Mapped[uuid.UUID] = _uuid_pk()
    product_code: Mapped[str] = mapped_column(String(40))
    clause_ref: Mapped[str] = mapped_column(String(40))
    position: Mapped[int] = mapped_column(Integer, default=0)
    title: Mapped[str] = mapped_column(String(300))
    section_ref: Mapped[str] = mapped_column(String(40), default="")
    section_path: Mapped[str] = mapped_column(String(300))
    parent_ref: Mapped[str | None] = mapped_column(String(40))
    text: Mapped[str] = mapped_column(Text)
    content_sha: Mapped[str | None] = mapped_column(String(64))
    embedding: Mapped[list[float] | None] = mapped_column(Vector())
    """Unsized: the dimension depends on `embedding_model`; queries filter by model."""
    embedding_model: Mapped[str | None] = mapped_column(String(80))
    search_tsv: Mapped[Any] = mapped_column(
        TSVECTOR,
        Computed("to_tsvector('english', coalesce(title, '') || ' ' || text)", persisted=True),
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        UniqueConstraint("product_code", "clause_ref", name="product_clause"),
        Index("ix_policy_clauses_search_tsv", "search_tsv", postgresql_using="gin"),
    )


class AuditLog(Base):
    """Append-only, hash-chained log of every agent step and human action.

    UPDATE, DELETE and TRUNCATE are blocked by triggers; `prev_hash` and
    `row_hash` are set by a BEFORE INSERT trigger, so the chain is computed in
    one place (the database) and any later tampering is detectable with
    `audit_verify_chain()`.
    """

    __tablename__ = "audit_log"

    # id, prev_hash and row_hash are assigned by the insert trigger under a lock,
    # so ids are gapless and in chain order even with concurrent writers.
    id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=False, server_default=FetchedValue()
    )
    event_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), unique=True, server_default=func.gen_random_uuid()
    )
    claim_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("claims.id", ondelete="RESTRICT"), index=True
    )
    actor_type: Mapped[ActorType] = mapped_column(_enum(ActorType, "actor_type"))
    actor_id: Mapped[str] = mapped_column(String(100))
    event_type: Mapped[str] = mapped_column(String(80))
    payload: Mapped[Json]
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    prev_hash: Mapped[str] = mapped_column(String(64), server_default=FetchedValue())
    row_hash: Mapped[str] = mapped_column(String(64), unique=True, server_default=FetchedValue())


class BillFingerprint(Base):
    """Every hospital bill the system has read, for duplicate-bill search.

    Lines are stored as (description, amount) pairs so a new bill can be
    compared with earlier ones from the same hospital without re-reading files.
    """

    __tablename__ = "bill_fingerprints"

    claim_number: Mapped[str] = mapped_column(String(40), primary_key=True)
    member_id: Mapped[str] = mapped_column(String(40))
    hospital_id: Mapped[str] = mapped_column(String(40), index=True)
    bill_number: Mapped[str] = mapped_column(String(60))
    admission_date: Mapped[date] = mapped_column(Date)
    gross_amount: Mapped[Decimal] = mapped_column(_money())
    lines: Mapped[Json]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ClaimJob(Base):
    """Work queue: one row per claim to process, picked up by the workers.

    Written in the same transaction as the claim, so a claim is never saved
    without its job (or the other way round). Workers take jobs with
    `FOR UPDATE SKIP LOCKED`; a job whose worker stopped holding it (crash,
    deploy) is taken again once its lease runs out.
    """

    __tablename__ = "claim_jobs"

    id: Mapped[uuid.UUID] = _uuid_pk()
    claim_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("claims.id", ondelete="CASCADE"), unique=True
    )
    status: Mapped[JobStatus] = mapped_column(
        _enum(JobStatus, "job_status"), server_default=JobStatus.QUEUED.value
    )
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    max_attempts: Mapped[int] = mapped_column(Integer, server_default="3")
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    locked_by: Mapped[str | None] = mapped_column(String(100))
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (Index("ix_claim_jobs_ready", "status", "run_after"),)
