"""Outputs of the extraction agent: per-field values with confidence and location."""

from __future__ import annotations

from decimal import Decimal
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from claimpilot.domain import (
    BoundingBox,
    ClaimDocuments,
    ClaimForm,
    DischargeSummary,
    DocumentType,
    HospitalBill,
)

GREEN_MIN = 0.90
AMBER_MIN = 0.70


class Band(StrEnum):
    """Traffic-light confidence shown next to every field in the reviewer UI."""

    GREEN = "green"
    AMBER = "amber"
    RED = "red"

    @classmethod
    def of(cls, confidence: float) -> Band:
        if confidence >= GREEN_MIN:
            return cls.GREEN
        if confidence >= AMBER_MIN:
            return cls.AMBER
        return cls.RED


class ExtractionRoute(StrEnum):
    TEXT = "text"
    """Masked page text to the cheap model (clean PDF or confident OCR)."""
    VISION = "vision"
    """Redacted page image to the reasoning model (poor scans, or text route failed)."""
    NONE = "none"
    """No LLM call was made (unreadable page, unmaskable PII, unsupported file)."""


class ExtractionStatus(StrEnum):
    OK = "ok"
    ESCALATED = "escalated"


class _Out(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ExtractedField(_Out):
    path: str
    value: str
    confidence: float = Field(ge=0, le=1)
    band: Band
    bbox: BoundingBox | None
    match: str | None = None
    """How the value was found on the page: exact, fuzzy, partial, or None if not found."""


class DocumentExtraction(_Out):
    file_name: str
    document_type: DocumentType | None
    status: ExtractionStatus
    route: ExtractionRoute
    model: str | None = None
    prompt_id: str | None = None
    attempts: int = 0
    text_source: str | None = None
    ocr_confidence: float | None = None
    pii_masked: int = 0
    fields: tuple[ExtractedField, ...] = ()
    content: ClaimForm | HospitalBill | DischargeSummary | None = None
    errors: tuple[str, ...] = ()
    escalation_reason: str = ""
    llm_calls: int = 0
    cost_inr: Decimal = Decimal("0")
    latency_ms: int = 0

    def field_map(self) -> dict[str, ExtractedField]:
        return {f.path: f for f in self.fields}


class ConsistencyIssue(_Out):
    code: str
    severity: Literal["info", "warning"]
    message: str
    paths: tuple[str, ...] = ()


class ClaimExtraction(_Out):
    status: ExtractionStatus
    documents: tuple[DocumentExtraction, ...]
    content: ClaimDocuments | None
    issues: tuple[ConsistencyIssue, ...] = ()
    escalation_reasons: tuple[str, ...] = ()
    llm_calls: int = 0
    tokens: int = 0
    cost_inr: Decimal = Decimal("0")
    latency_ms: int = 0
