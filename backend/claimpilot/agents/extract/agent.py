"""Extraction agent: uploaded files in, validated claim documents out.

For each file:
1. load it (PDF text layer, or OCR for scans) and work out which document it is
2. mask personal data; refuse to call any LLM if masking cannot be confirmed
3. route: clean text goes to the cheap text model, poor scans to the vision model
4. parse the reply into Pydantic and the domain model (arithmetic and dates are
   validated), re-asking with the errors up to `max_retries` times
5. if the text route still fails and a page image exists, try the vision route once
6. restore personal data, locate every value on the page, score confidence

Anything that cannot be extracted with confidence is escalated to a human with
a reason, never guessed.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import TypeVar

from pydantic import BaseModel

from claimpilot.agents.extract import consistency
from claimpilot.agents.extract.fields import flatten
from claimpilot.agents.extract.locate import Location, locate
from claimpilot.agents.extract.models import (
    Band,
    ClaimExtraction,
    DocumentExtraction,
    ExtractedField,
    ExtractionRoute,
    ExtractionStatus,
)
from claimpilot.agents.extract.schemas import (
    OUTPUT_MODELS,
    DomainDoc,
    to_domain,
    unmask_model,
)
from claimpilot.config import Settings
from claimpilot.documents import Page, TextSource, UnsupportedDocumentError, load_bytes
from claimpilot.documents.classify import classify_rules, classify_with_llm
from claimpilot.domain import (
    ClaimDocuments,
    ClaimForm,
    DischargeSummary,
    DocumentType,
    HospitalBill,
    canonical,
)
from claimpilot.guardrails.budget import ClaimBudget
from claimpilot.guardrails.pii import MaskedPage, PIIKind, PIILeakError, PIIVault, mask_page
from claimpilot.guardrails.structured import StructuredResult, complete_structured
from claimpilot.llm import ImagePart, LLMClient, LLMRequest, Message
from claimpilot.prompts import load_prompt

REQUIRED_PII: dict[DocumentType, frozenset[PIIKind]] = {
    DocumentType.CLAIM_FORM: frozenset(
        {PIIKind.PERSON, PIIKind.POLICY, PIIKind.MEMBER, PIIKind.DOB, PIIKind.PHONE}
    ),
    DocumentType.HOSPITAL_BILL: frozenset({PIIKind.PERSON}),
    DocumentType.DISCHARGE_SUMMARY: frozenset({PIIKind.PERSON}),
}
"""Personal data every page of this type carries. If masking finds less, the page
is probably misread, and we cannot be sure nothing personal slips through."""

ROUTE_BASE: dict[tuple[ExtractionRoute, TextSource], float] = {
    (ExtractionRoute.TEXT, TextSource.PDF_TEXT): 0.98,
    (ExtractionRoute.TEXT, TextSource.OCR): 0.95,
    (ExtractionRoute.VISION, TextSource.PDF_TEXT): 0.92,
    (ExtractionRoute.VISION, TextSource.OCR): 0.88,
}
RETRY_PENALTY = 0.03
NOT_FOUND_FACTOR = 0.6
UNLOCATABLE_SUFFIXES = (".category", ".hospital_id", ".clinical_summary")
UNLOCATABLE_FACTOR = 0.95
MIN_OCR_WORDS = 40
DOCUMENT_ORDER = (
    DocumentType.CLAIM_FORM,
    DocumentType.HOSPITAL_BILL,
    DocumentType.DISCHARGE_SUMMARY,
)


def field_confidence(
    path: str, loc: Location | None, route: ExtractionRoute, source: TextSource, attempts: int
) -> float:
    base = ROUTE_BASE[(route, source)] - RETRY_PENALTY * max(0, attempts - 1)
    if loc is not None:
        return round(max(0.0, min(1.0, base * loc.confidence)), 4)
    if path.endswith(UNLOCATABLE_SUFFIXES):
        return round(base * UNLOCATABLE_FACTOR, 4)
    return round(base * NOT_FOUND_FACTOR, 4)


def build_fields(
    page: Page, doc_type: DocumentType, doc: BaseModel, route: ExtractionRoute, attempts: int
) -> tuple[ExtractedField, ...]:
    flat = flatten(doc_type, doc)
    locations = locate(page, flat)
    out = []
    for path, value in flat:
        loc = locations.get(path)
        conf = field_confidence(path, loc, route, page.source, attempts)
        out.append(
            ExtractedField(
                path=path,
                value=canonical(value),
                confidence=conf,
                band=Band.of(conf),
                bbox=loc.bbox if loc else None,
                match=loc.kind.value if loc else None,
            )
        )
    return tuple(out)


@dataclass
class _Attempt:
    route: ExtractionRoute
    model: str
    result: StructuredResult[BaseModel]


@dataclass
class ExtractionAgent:
    llm: LLMClient
    text_model: str
    vision_model: str
    ocr_min_confidence: float = 0.85
    max_retries: int = 2
    prompt_version: str = "v1"
    max_llm_calls: int = 12
    max_tokens: int = 60_000
    known_pii: list[tuple[PIIKind, str]] = field(default_factory=list)

    @classmethod
    def from_settings(cls, settings: Settings, llm: LLMClient) -> ExtractionAgent:
        return cls(
            llm=llm,
            text_model=settings.cheap_model,
            vision_model=settings.reasoning_model,
            ocr_min_confidence=settings.ocr_min_confidence,
            max_retries=settings.extraction_max_retries,
            max_llm_calls=settings.max_llm_calls_per_claim,
            max_tokens=settings.max_tokens_per_claim,
        )

    def new_budget(self) -> ClaimBudget:
        return ClaimBudget(max_calls=self.max_llm_calls, max_tokens=self.max_tokens)

    # ------------------------------------------------------------------ routing

    def choose_route(self, page: Page, masked: MaskedPage) -> ExtractionRoute:
        if page.source is TextSource.PDF_TEXT:
            return ExtractionRoute.TEXT
        if page.mean_confidence >= self.ocr_min_confidence and len(page.words) >= MIN_OCR_WORDS:
            return ExtractionRoute.TEXT
        return ExtractionRoute.VISION if masked.image else ExtractionRoute.NONE

    def _request(
        self, doc_type: DocumentType, masked: MaskedPage, route: ExtractionRoute
    ) -> tuple[LLMRequest, str]:
        prompt = load_prompt(f"extract/{doc_type.value}", self.prompt_version)
        output_model = OUTPUT_MODELS[doc_type]
        doc = f"<document>\n{masked.text}\n</document>"
        if route is ExtractionRoute.VISION and masked.image:
            message = Message.user(
                ImagePart("image/jpeg", masked.image),
                "The image is the page. Below is OCR text of the same page; it may contain "
                "reading errors, so trust the image where they differ.\n" + doc,
            )
        else:
            message = Message.user("Page text:\n" + doc)
        request = LLMRequest(
            system=prompt.text,
            messages=(message,),
            json_schema=output_model.model_json_schema(),
            schema_name=doc_type.value,
            max_tokens=4000,
            purpose=f"{prompt.id}/{route.value}",
        )
        return request, prompt.id

    def _call(
        self,
        doc_type: DocumentType,
        masked: MaskedPage,
        route: ExtractionRoute,
        vault: PIIVault,
        budget: ClaimBudget,
    ) -> tuple[_Attempt, str]:
        request, prompt_id = self._request(doc_type, masked, route)
        model = self.vision_model if route is ExtractionRoute.VISION else self.text_model
        result: StructuredResult[BaseModel] = complete_structured(
            self.llm,
            request,
            model,
            OUTPUT_MODELS[doc_type],
            budget,
            max_retries=self.max_retries,
            post_validate=lambda out: to_domain(unmask_model(out, vault)),
            redact=vault.remask,
        )
        return _Attempt(route, model, result), prompt_id

    # --------------------------------------------------------------- documents

    def extract_page(
        self,
        page: Page,
        doc_type: DocumentType,
        vault: PIIVault,
        budget: ClaimBudget,
        *,
        file_name: str = "",
        masked: MaskedPage | None = None,
    ) -> DocumentExtraction:
        calls_before, cost_before = len(budget.calls), budget.cost_inr
        latency_before = budget.latency_ms
        info: dict[str, object] = {
            "file_name": file_name,
            "document_type": doc_type,
            "text_source": page.source.value,
            "ocr_confidence": round(page.mean_confidence, 4)
            if page.source is TextSource.OCR
            else None,
            "route": ExtractionRoute.NONE,
        }

        def finish(**values: object) -> DocumentExtraction:
            return DocumentExtraction.model_validate(
                info
                | values
                | {
                    "llm_calls": len(budget.calls) - calls_before,
                    "cost_inr": budget.cost_inr - cost_before,
                    "latency_ms": budget.latency_ms - latency_before,
                }
            )

        def escalate(reason: str) -> DocumentExtraction:
            return finish(status=ExtractionStatus.ESCALATED, escalation_reason=reason)

        if masked is None:
            try:
                masked = mask_page(page, vault, self.known_pii)
            except PIILeakError as e:
                return escalate(f"personal data could not be masked: {e}")
        info["pii_masked"] = len(masked.spans)
        missing = REQUIRED_PII[doc_type] - {s.kind for s in masked.spans}
        if missing:
            return escalate(
                "page unreadable: could not find "
                + ", ".join(sorted(k.value.lower() for k in missing))
                + " to mask, so it was not sent to any model"
            )

        route = self.choose_route(page, masked)
        if route is ExtractionRoute.NONE:
            return escalate("scan too poor for text extraction and no page image available")
        attempt, prompt_id = self._call(doc_type, masked, route, vault, budget)
        attempts, errors = attempt.result.attempts, list(attempt.result.errors)
        if (
            not attempt.result.ok
            and route is ExtractionRoute.TEXT
            and masked.image
            and ("cap reached" not in attempt.result.escalation_reason)
        ):
            attempt, prompt_id = self._call(doc_type, masked, ExtractionRoute.VISION, vault, budget)
            attempts += attempt.result.attempts
            errors += attempt.result.errors

        info |= {
            "model": attempt.model,
            "prompt_id": prompt_id,
            "attempts": attempts,
            "errors": tuple(errors),
            "route": attempt.route,
        }
        if attempt.result.value is None:
            return escalate(attempt.result.escalation_reason)
        content = to_domain(unmask_model(attempt.result.value, vault))
        return finish(
            status=ExtractionStatus.OK,
            content=content,
            fields=build_fields(page, doc_type, content, attempt.route, attempt.result.attempts),
        )

    def extract_file(
        self,
        data: bytes,
        file_name: str,
        vault: PIIVault,
        budget: ClaimBudget,
        *,
        expected: DocumentType | None = None,
    ) -> tuple[DocumentExtraction, Page | None]:
        try:
            page = load_bytes(data, file_name, render=True)
        except (UnsupportedDocumentError, OSError, ValueError) as e:
            return DocumentExtraction(
                file_name=file_name,
                document_type=expected,
                status=ExtractionStatus.ESCALATED,
                route=ExtractionRoute.NONE,
                escalation_reason=f"could not read file: {e}",
            ), None
        try:
            masked = mask_page(page, vault, self.known_pii)
        except PIILeakError as e:
            return DocumentExtraction(
                file_name=file_name,
                document_type=expected,
                status=ExtractionStatus.ESCALATED,
                route=ExtractionRoute.NONE,
                text_source=page.source.value,
                escalation_reason=f"personal data could not be masked: {e}",
            ), page
        doc_type = expected or classify_rules(page).document_type
        if doc_type is None:
            doc_type = classify_with_llm(
                masked.text, self.llm, self.text_model, budget
            ).document_type
        if doc_type is None:
            return DocumentExtraction(
                file_name=file_name,
                document_type=None,
                status=ExtractionStatus.ESCALATED,
                route=ExtractionRoute.NONE,
                text_source=page.source.value,
                escalation_reason="could not tell which claim document this is",
            ), page
        return self.extract_page(
            page, doc_type, vault, budget, file_name=file_name, masked=masked
        ), page

    # ------------------------------------------------------------------- claims

    def extract_claim(
        self,
        files: Sequence[tuple[str, bytes]],
        *,
        budget: ClaimBudget | None = None,
        known_pii: Iterable[tuple[PIIKind, str]] = (),
    ) -> ClaimExtraction:
        """Extract a whole claim from its uploaded files (claim form, bill, discharge
        summary, in any order). One vault per claim keeps tokens stable across files."""
        budget = budget or self.new_budget()
        vault = PIIVault()
        agent = self if not known_pii else _with_known(self, known_pii)
        docs = [agent.extract_file(data, name, vault, budget)[0] for name, data in files]

        reasons = [
            f"{d.file_name}: {d.escalation_reason}"
            for d in docs
            if d.status is ExtractionStatus.ESCALATED
        ]
        by_type: dict[DocumentType, DocumentExtraction] = {}
        for d in docs:
            if d.document_type is None:
                continue
            if d.document_type in by_type:
                reasons.append(f"more than one {d.document_type.value} uploaded")
            by_type.setdefault(d.document_type, d)
        reasons += [f"missing {t.value}" for t in DOCUMENT_ORDER if t not in by_type]

        def content(t: DocumentType) -> DomainDoc | None:
            d = by_type.get(t)
            return d.content if d and d.status is ExtractionStatus.OK else None

        form = _typed(content(DocumentType.CLAIM_FORM), ClaimForm)
        bill = _typed(content(DocumentType.HOSPITAL_BILL), HospitalBill)
        ds = _typed(content(DocumentType.DISCHARGE_SUMMARY), DischargeSummary)
        claim_docs = (
            ClaimDocuments(claim_form=form, hospital_bill=bill, discharge_summary=ds)
            if form and bill and ds
            else None
        )
        return ClaimExtraction(
            status=ExtractionStatus.ESCALATED if reasons else ExtractionStatus.OK,
            documents=tuple(docs),
            content=claim_docs,
            issues=tuple(consistency.check(form, bill, ds)),
            escalation_reasons=tuple(reasons),
            llm_calls=len(budget.calls),
            tokens=budget.tokens_used,
            cost_inr=budget.cost_inr.quantize(Decimal("0.0001")),
            latency_ms=budget.latency_ms,
        )


D = TypeVar("D", ClaimForm, HospitalBill, DischargeSummary)


def _typed(doc: DomainDoc | None, kind: type[D]) -> D | None:
    return doc if isinstance(doc, kind) else None


def _with_known(agent: ExtractionAgent, known: Iterable[tuple[PIIKind, str]]) -> ExtractionAgent:
    return ExtractionAgent(
        llm=agent.llm,
        text_model=agent.text_model,
        vision_model=agent.vision_model,
        ocr_min_confidence=agent.ocr_min_confidence,
        max_retries=agent.max_retries,
        prompt_version=agent.prompt_version,
        max_llm_calls=agent.max_llm_calls,
        max_tokens=agent.max_tokens,
        known_pii=[*agent.known_pii, *known],
    )
