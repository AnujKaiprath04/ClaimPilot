"""Typed domain model for claims, policies and documents (Pydantic v2)."""

from claimpilot.domain.claim import (
    ClaimLabel,
    ClaimStatus,
    Decision,
    DecisionReason,
    FieldLabel,
    FraudPattern,
    ReasonCode,
    RenderedDocument,
    Route,
    SyntheticClaim,
)
from claimpilot.domain.common import BoundingBox, DocumentType, Gender, Money, to_inr
from claimpilot.domain.documents import (
    BillCategory,
    BillLineItem,
    ClaimDocuments,
    ClaimForm,
    DischargeSummary,
    Hospital,
    HospitalBill,
    Patient,
)
from claimpilot.domain.policy import InsuredMember, Policy, PolicyTerms

__all__ = [
    "BillCategory",
    "BillLineItem",
    "BoundingBox",
    "ClaimDocuments",
    "ClaimForm",
    "ClaimLabel",
    "ClaimStatus",
    "Decision",
    "DecisionReason",
    "DischargeSummary",
    "DocumentType",
    "FieldLabel",
    "FraudPattern",
    "Gender",
    "Hospital",
    "HospitalBill",
    "InsuredMember",
    "Money",
    "Patient",
    "Policy",
    "PolicyTerms",
    "ReasonCode",
    "RenderedDocument",
    "Route",
    "SyntheticClaim",
    "to_inr",
]
