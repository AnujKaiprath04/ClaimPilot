"""Request and response models: the API's typed contract (and the TypeScript client's).

Reviewers see everything the AI produced. Claimants see their claim's status,
the amount, and a plain message; never fraud scores, alerts or reviewer notes.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from claimpilot.agents.decision.models import ClaimDecision, ReviewAction
from claimpilot.agents.policy.models import PolicyAssessment
from claimpilot.db.models import ActorType, StepStatus, UserRole
from claimpilot.domain import BoundingBox, ClaimStatus, Decision, DocumentType, ReasonCode, Route
from claimpilot.fraud.agent import FraudAssessment


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


# ------------------------------------------------------------------ auth
class LoginRequest(ApiModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=200)


class UserOut(ApiModel):
    id: uuid.UUID
    email: str
    full_name: str
    role: UserRole


class TokenResponse(ApiModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105 - not a secret
    expires_at: datetime
    user: UserOut


# ------------------------------------------------------------------ claims
class ClaimCreated(ApiModel):
    claim_number: str
    status: ClaimStatus
    documents: int


class ClaimSummary(ApiModel):
    claim_number: str
    status: ClaimStatus
    policy_number: str
    member_id: str
    claimed_amount: Decimal
    submitted_at: datetime
    sla_due_at: datetime | None
    ai_decision: Decision | None
    ai_payable_amount: Decimal | None
    ai_confidence: float | None
    route: Route | None
    risk_score: float | None
    final_decision: Decision | None
    final_payable_amount: Decimal | None
    llm_calls: int
    cost_inr: Decimal


class QueueItem(ClaimSummary):
    route_reasons: list[str]
    sla_breached: bool


class DocumentOut(ApiModel):
    id: uuid.UUID
    file_name: str
    document_type: DocumentType | None
    mime_type: str
    page_count: int


class FieldOut(ApiModel):
    document_id: uuid.UUID
    path: str
    value: str
    confidence: float
    band: str
    bbox: BoundingBox | None
    corrected_value: str | None = None


class StepOut(ApiModel):
    id: uuid.UUID
    run_id: uuid.UUID
    sequence: int
    node: str
    status: StepStatus
    started_at: datetime
    latency_ms: int
    input_tokens: int
    output_tokens: int
    cost_inr: Decimal
    model: str | None
    prompt_version: str | None
    summary: dict[str, Any] | None
    error: str | None


class ReviewOut(ApiModel):
    reviewer_id: uuid.UUID
    action: str
    ai_recommendation: Decision | None
    is_override: bool
    override_reason_code: str | None
    note: str | None
    payable_amount: Decimal | None
    created_at: datetime


class ClaimDetail(ClaimSummary):
    """Everything a reviewer needs on one screen."""

    awaiting_review: bool
    documents: list[DocumentOut]
    fields: list[FieldOut]
    decision: ClaimDecision | None
    policy: PolicyAssessment | None
    fraud: FraudAssessment | None
    steps: list[StepOut]
    reviews: list[ReviewOut]


class ClaimantClaim(ApiModel):
    """What the policyholder sees."""

    claim_number: str
    status: ClaimStatus
    submitted_at: datetime
    claimed_amount: Decimal
    payable_amount: Decimal | None
    """Set only once the claim is decided."""
    message: str
    documents: list[DocumentOut]


# ------------------------------------------------------------------ review
class ReviewRequest(ApiModel):
    action: ReviewAction
    decision: Decision | None = None
    payable_amount: Decimal | None = Field(default=None, ge=0)
    reason_code: ReasonCode | None = None
    note: str = Field(default="", max_length=2000)


# ------------------------------------------------------------------ live progress
class ClaimEvent(ApiModel):
    """One server-sent event: a finished graph step, or the claim's new status."""

    kind: Literal["step", "status"]
    claim_number: str
    status: ClaimStatus
    step: StepOut | None = None
    final: bool = False
    """True on the last event: the claim is decided, waiting for a reviewer, or failed."""
    error: str | None = None
    """Set if processing failed; the claim then needs an operator."""


# ------------------------------------------------------------------ audit & ops
class AuditEntry(ApiModel):
    id: int
    occurred_at: datetime
    actor_type: ActorType
    actor_id: str
    event_type: str
    payload: dict[str, Any]
    row_hash: str


class AuditTrail(ApiModel):
    claim_number: str
    entries: list[AuditEntry]
    chain_intact: bool
    """The whole audit log's hash chain verified end to end."""


class OpsSummary(ApiModel):
    claims: int
    by_status: dict[str, int]
    by_route: dict[str, int]
    straight_through_rate: float | None
    awaiting_review: int
    sla_breached: int
    override_rate: float | None
    avg_cost_inr: Decimal | None
    avg_llm_calls: float | None
    avg_processing_ms: float | None


class ErrorOut(ApiModel):
    detail: str


class GateCheck(ApiModel):
    label: str
    metric: str
    value: float | None
    threshold: float
    direction: Literal["min", "max"]
    baseline: float | None
    tolerance: float | None
    status: Literal["pass", "fail", "regressed", "missing"]
    note: str


class GateSuite(ApiModel):
    name: str
    report: str
    passed: bool
    seconds: float | None
    exit_code: int | None
    checks: list[GateCheck]


class GateReport(ApiModel):
    """The last eval gate run for one profile (offline in CI, or live)."""

    profile: str
    description: str
    passed: bool
    finished_at: datetime
    suites: list[GateSuite]


class EvalReport(ApiModel):
    name: str
    """File stem, e.g. "pipeline-oracle-n300"."""
    kind: Literal["pipeline", "policy", "extraction", "fraud", "other"]
    mode: str
    updated_at: datetime
    metrics: dict[str, Any]
    markdown: str
