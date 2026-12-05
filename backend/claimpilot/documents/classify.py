"""Decide which of the three claim documents a page is.

Title keywords settle almost every real upload, so this is rules first. When no
rule fires, the caller can fall back to a cheap LLM (`classify_with_llm`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict

from claimpilot.documents.page import Page
from claimpilot.domain import DocumentType
from claimpilot.guardrails.budget import ClaimBudget
from claimpilot.guardrails.structured import complete_structured
from claimpilot.llm import LLMClient, LLMRequest, Message

HEADER_LINES = 12
"""Titles sit at the top of the page; only these lines are searched first."""

_RULES: tuple[tuple[DocumentType, re.Pattern[str]], ...] = (
    (DocumentType.DISCHARGE_SUMMARY, re.compile(r"discharge\s+summary", re.I)),
    (DocumentType.CLAIM_FORM, re.compile(r"claim\s+form|to\s+be\s+filled\s+in\s+by", re.I)),
    (
        DocumentType.HOSPITAL_BILL,
        re.compile(r"\b(final|in-?patient|inpatient)\b.{0,20}\bbill\b|bill\s+cum\s+receipt", re.I),
    ),
    (DocumentType.HOSPITAL_BILL, re.compile(r"\bbill\s+no\b|net\s+payable", re.I)),
)


@dataclass(frozen=True, slots=True)
class Classification:
    document_type: DocumentType | None
    method: str
    """'rules', 'llm' or 'none'."""
    evidence: str = ""


def classify_rules(page: Page) -> Classification:
    header = "\n".join(line.text for line in page.lines[:HEADER_LINES])
    body = "\n".join(line.text for line in page.lines)
    for text in (header, body):
        for doc_type, pattern in _RULES:
            if m := pattern.search(text):
                return Classification(doc_type, "rules", m.group(0))
    return Classification(None, "none")


class _LLMClassification(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_type: DocumentType | None


def classify_with_llm(
    page_text: str, llm: LLMClient, model_spec: str, budget: ClaimBudget
) -> Classification:
    """Fallback for pages no rule matches. `page_text` must already be PII-masked."""
    request = LLMRequest(
        system=(
            "You classify one page from an Indian health insurance reimbursement claim. "
            "Answer claim_form, hospital_bill, discharge_summary, or null if it is none of these."
        ),
        messages=(Message.user(page_text[:4000]),),
        json_schema=_LLMClassification.model_json_schema(),
        schema_name="document_type",
        max_tokens=100,
        purpose="classify",
    )
    result = complete_structured(
        llm, request, model_spec, _LLMClassification, budget, max_retries=1
    )
    if result.value is None or result.value.document_type is None:
        return Classification(None, "llm", result.escalation_reason)
    return Classification(result.value.document_type, "llm")
