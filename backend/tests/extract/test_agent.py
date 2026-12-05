from __future__ import annotations

import io
import json
from pathlib import Path

from PIL import Image

from claimpilot.agents.extract.agent import ExtractionAgent
from claimpilot.agents.extract.models import Band, ExtractionRoute, ExtractionStatus
from claimpilot.agents.extract.schemas import to_output
from claimpilot.config import Settings
from claimpilot.documents import TextSource
from claimpilot.domain import DocumentType, SyntheticClaim
from claimpilot.guardrails.pii import PIIVault
from claimpilot.llm import ImagePart, LLMClient, LLMRequest, TextPart
from tests.extract.conftest import claim_files, make_agent, truth
from tests.helpers import make_page


def _sent_text(request: LLMRequest) -> str:
    return " ".join(p.text for m in request.messages for p in m.parts if isinstance(p, TextPart))


def test_extracts_whole_claim_without_sending_pii(
    digital_dataset: Path, digital_claims: list[SyntheticClaim]
) -> None:
    claim = digital_claims[0]
    agent, fake = make_agent(truth(claim))
    result = agent.extract_claim(claim_files(digital_dataset, claim))

    assert result.status is ExtractionStatus.OK, result.escalation_reasons
    assert result.content == claim.documents
    assert result.llm_calls == 3 and result.cost_inr > 0
    assert {d.route for d in result.documents} == {ExtractionRoute.TEXT}
    assert all(d.prompt_id and d.prompt_id.startswith("extract/") for d in result.documents)

    d = claim.documents
    secrets = [
        d.claim_form.patient.name,
        d.claim_form.patient.member_id,
        d.claim_form.policy_number,
        d.discharge_summary.treating_doctor[4:],
    ]
    for request, _ in fake.calls:
        sent = _sent_text(request).casefold()
        assert not [s for s in secrets if s.casefold() in sent]

    fields = {f.path: f for doc in result.documents for f in doc.fields}
    labelled = {lb.path: lb for lb in claim.fields}
    assert set(labelled) <= set(fields)
    for path, label in labelled.items():
        assert fields[path].value == label.value
        bbox = fields[path].bbox
        assert bbox is not None and bbox.iou(label.bbox) > 0.5
    assert fields["claim_form.patient.name"].band is Band.GREEN


def test_retries_with_feedback_then_succeeds(
    digital_dataset: Path, digital_claims: list[SyntheticClaim]
) -> None:
    claim = digital_claims[1]
    good = truth(claim)
    seen: list[str] = []

    def responder(request: LLMRequest, model: str) -> str:
        seen.append(request.schema_name)
        if request.schema_name == "hospital_bill" and seen.count("hospital_bill") == 1:
            bad = json.loads(good(request, model))
            bad["gross_amount"] = "1.00"
            return json.dumps(bad)
        return good(request, model)

    agent, fake = make_agent(responder)
    result = agent.extract_claim(claim_files(digital_dataset, claim))
    bill = next(x for x in result.documents if x.document_type is DocumentType.HOSPITAL_BILL)
    assert bill.status is ExtractionStatus.OK and bill.attempts == 2
    assert "gross_amount" in bill.errors[0]
    retry = next(
        r for r, _ in fake.calls if r.schema_name == "hospital_bill" and len(r.messages) == 3
    )
    assert "failed validation" in _sent_text(retry)
    assert all(f.confidence < 0.98 for f in bill.fields), "a retry lowers confidence"


def test_text_failure_falls_back_to_vision(
    digital_dataset: Path, digital_claims: list[SyntheticClaim]
) -> None:
    claim = digital_claims[2]
    good = truth(claim)

    def responder(request: LLMRequest, model: str) -> str:
        if request.schema_name == "discharge_summary" and model == "text":
            return "{}"
        return good(request, model)

    agent, fake = make_agent(responder)
    result = agent.extract_claim(claim_files(digital_dataset, claim))
    ds = next(x for x in result.documents if x.document_type is DocumentType.DISCHARGE_SUMMARY)
    assert ds.status is ExtractionStatus.OK
    assert ds.route is ExtractionRoute.VISION and ds.model == "fake:vision"
    assert ds.attempts == 4  # 3 text attempts, then vision first time
    vision_req = next(r for r, m in fake.calls if m == "vision")
    assert any(isinstance(p, ImagePart) for p in vision_req.messages[0].parts)


def test_escalates_when_nothing_validates(
    digital_dataset: Path, digital_claims: list[SyntheticClaim]
) -> None:
    claim = digital_claims[3]
    agent, fake = make_agent(lambda request, model: "{}")
    result = agent.extract_claim(claim_files(digital_dataset, claim))
    assert result.status is ExtractionStatus.ESCALATED
    assert result.content is None
    assert len(result.escalation_reasons) == 3
    first = result.documents[0]
    assert first.status is ExtractionStatus.ESCALATED and first.attempts == 6
    assert "still invalid" in first.escalation_reason
    # Default budget is 12 calls: 6 for the first document, 6 for the second, none left.
    assert len(fake.calls) == 12
    assert "cap reached" in result.documents[2].escalation_reason


def test_missing_and_unreadable_documents_escalate(
    digital_dataset: Path, digital_claims: list[SyntheticClaim]
) -> None:
    claim = digital_claims[4]
    agent, _fake = make_agent(truth(claim))
    files = [f for f in claim_files(digital_dataset, claim) if "discharge" not in f[0]]
    files.append(("notes.txt", b"hello"))
    result = agent.extract_claim(files)
    assert result.status is ExtractionStatus.ESCALATED
    assert "missing discharge_summary" in result.escalation_reasons
    assert any("unsupported file type" in r for r in result.escalation_reasons)
    assert result.content is None


def test_unmaskable_page_is_never_sent() -> None:
    agent, fake = make_agent(lambda r, m: "{}")
    page = make_page(
        "IN-PATIENT FINAL BILL\nPatlent Nme | Asha Rao\nGross Amount | 100.00",
        source=TextSource.OCR,
    )
    out = agent.extract_page(page, DocumentType.HOSPITAL_BILL, PIIVault(), agent.new_budget())
    assert out.status is ExtractionStatus.ESCALATED and out.route is ExtractionRoute.NONE
    assert "person" in out.escalation_reason
    assert fake.calls == []


def test_low_ocr_confidence_goes_to_vision(digital_claims: list[SyntheticClaim]) -> None:
    claim = digital_claims[0]
    bill = to_output(claim.documents.hospital_bill).model_dump_json()
    agent, fake = make_agent(lambda r, m: bill)
    page = make_page(
        f"FINAL BILL\nPatient Name: | {claim.documents.hospital_bill.patient_name}",
        source=TextSource.OCR,
        confidence=0.5,
        image=_jpeg(),
    )
    out = agent.extract_page(page, DocumentType.HOSPITAL_BILL, PIIVault(), agent.new_budget())
    assert out.route is ExtractionRoute.VISION and fake.calls[0][1] == "vision"
    assert out.status is ExtractionStatus.OK
    located = [f for f in out.fields if f.bbox is not None]
    assert all(f.band is not Band.GREEN for f in out.fields if f.bbox is None)
    assert located, "patient name is found on the page"


def test_from_settings() -> None:
    settings = Settings.model_validate(
        {
            "cheap_model": "groq:a",
            "reasoning_model": "anthropic:b",
            "extraction_max_retries": 1,
            "max_llm_calls_per_claim": 5,
        }
    )
    agent = ExtractionAgent.from_settings(settings, LLMClient())
    assert (agent.text_model, agent.vision_model, agent.max_retries, agent.max_llm_calls) == (
        "groq:a",
        "anthropic:b",
        1,
        5,
    )


def _jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (100, 140), "white").save(buf, format="JPEG")
    return buf.getvalue()
