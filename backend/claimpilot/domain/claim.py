"""Claim lifecycle enums and the decision/ground-truth models."""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field

from claimpilot.domain.common import BoundingBox, DocumentType, DomainModel, Money
from claimpilot.domain.documents import ClaimDocuments
from claimpilot.domain.policy import Policy


class ClaimStatus(StrEnum):
    SUBMITTED = "submitted"
    PROCESSING = "processing"
    IN_REVIEW = "in_review"
    INFO_REQUESTED = "info_requested"
    APPROVED = "approved"
    PARTIALLY_APPROVED = "partially_approved"
    REJECTED = "rejected"


class Decision(StrEnum):
    """APPROVE: paid in full after the standard co-pay.
    PARTIAL: some deduction beyond co-pay (sub-limits, non-payables, caps).
    REJECT: nothing payable (exclusion, waiting period, fraud)."""

    APPROVE = "approve"
    PARTIAL = "partial"
    REJECT = "reject"


class Route(StrEnum):
    AUTO_APPROVE = "auto_approve"
    AUTO_REJECT = "auto_reject"
    HUMAN_REVIEW = "human_review"


class FraudPattern(StrEnum):
    INFLATED_BILL = "inflated_bill"
    EARLY_POLICY_CLAIM = "early_policy_claim"
    DUPLICATE_BILL = "duplicate_bill"
    UNUSUAL_LENGTH_OF_STAY = "unusual_length_of_stay"


class ReasonCode(StrEnum):
    COPAY = "copay"
    ROOM_RENT_LIMIT = "room_rent_limit"
    ICU_LIMIT = "icu_limit"
    NON_PAYABLE_ITEMS = "non_payable_items"
    CATARACT_LIMIT = "cataract_limit"
    SUM_INSURED_LIMIT = "sum_insured_limit"
    INITIAL_WAITING_PERIOD = "initial_waiting_period"
    SPECIFIC_DISEASE_WAITING = "specific_disease_waiting"
    PRE_EXISTING_DISEASE_WAITING = "pre_existing_disease_waiting"
    POLICY_NOT_IN_FORCE = "policy_not_in_force"
    FRAUD_SUSPECTED = "fraud_suspected"


class DecisionReason(DomainModel):
    code: ReasonCode
    clause_ref: str = Field(description="Clause id in the policy wording, e.g. 'Excl03'")
    detail: str
    amount_deducted: Money | None = None


class FieldLabel(DomainModel):
    """Ground truth for one extractable field: its value and where it is printed."""

    path: str = Field(
        description="Dotted path into ClaimDocuments, e.g. 'hospital_bill.net_amount'"
    )
    document: DocumentType
    value: str
    bbox: BoundingBox


class RenderedDocument(DomainModel):
    document_type: DocumentType
    file_path: str = Field(description="Relative to the dataset root")
    mime_type: str
    is_scanned: bool
    page_count: int = Field(ge=1)
    degradations: tuple[str, ...] = ()
    sha256: str


class ClaimLabel(DomainModel):
    """What a perfect system would output for this claim."""

    expected_decision: Decision
    claimed_amount: Money
    payable_amount: Money
    reasons: tuple[DecisionReason, ...]
    is_fraud: bool
    fraud_patterns: tuple[FraudPattern, ...] = ()
    duplicate_of: str | None = None
    scenario: str = Field(description="Generator scenario that produced this claim")


class SyntheticClaim(DomainModel):
    """One generated claim: policy + document contents + ground truth."""

    claim_id: str
    member_id: str
    policy: Policy
    documents: ClaimDocuments
    label: ClaimLabel
    rendered: tuple[RenderedDocument, ...] = ()
    fields: tuple[FieldLabel, ...] = ()
