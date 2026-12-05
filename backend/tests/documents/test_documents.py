from __future__ import annotations

from pathlib import Path

import pytest

from claimgen.dataset import load_claims
from claimpilot.documents import (
    TextSource,
    UnsupportedDocumentError,
    Word,
    group_lines,
    load_bytes,
    load_document,
)
from claimpilot.documents.classify import classify_rules, classify_with_llm
from claimpilot.domain import BoundingBox, DocumentType
from claimpilot.guardrails.budget import ClaimBudget
from claimpilot.llm import FakeProvider, LLMClient
from tests.helpers import make_page


def _word(text: str, x0: float, yc: float, h: float = 0.01) -> Word:
    return Word(text, BoundingBox(page=0, x0=x0, y0=yc - h / 2, x1=x0 + 0.05, y1=yc + h / 2))


def test_group_lines_follows_skew() -> None:
    # Two table rows on a page tilted so each row drifts down 0.03 across the page.
    slope = 0.03 / 0.8
    row1 = [_word(t, x, 0.30 + slope * x) for t, x in (("Nursing", 0.1), ("4", 0.5), ("655", 0.9))]
    row2 = [_word(t, x, 0.315 + slope * x) for t, x in (("CBC", 0.1), ("1", 0.5), ("465", 0.9))]
    flat = group_lines(row1 + row2)
    assert len(flat) != 2 or flat[0].text != "Nursing 4 655", "without slope rows get mixed"
    skewed = group_lines(row1 + row2, slope)
    assert [line.text for line in skewed] == ["Nursing 4 655", "CBC 1 465"]


def test_layout_text_marks_columns() -> None:
    page = make_page("Bill No.: | MCH/IP/25/1 | Bill Date: | 13-Jun-2025")
    assert page.layout_text() == "Bill No.: | MCH/IP/25/1 | Bill Date: | 13-Jun-2025"


def test_pdf_text_layer_skips_watermark(digital_dataset: Path) -> None:
    claim = load_claims(digital_dataset / "claims.jsonl")[0]
    bill = next(r for r in claim.rendered if r.document_type == DocumentType.HOSPITAL_BILL)
    page = load_document(digital_dataset / bill.file_path)
    assert page.source is TextSource.PDF_TEXT and page.image is None
    words = {w.text for w in page.words}
    assert "SYNTHETIC" not in words, "rotated watermark text is ignored"
    assert claim.documents.hospital_bill.bill_number in words
    rendered = load_document(digital_dataset / bill.file_path, render=True)
    assert rendered.image is not None and rendered.source is TextSource.PDF_TEXT


def test_scan_is_ocred(scanned_dataset: Path) -> None:
    claim = load_claims(scanned_dataset / "claims.jsonl")[0]
    form = next(r for r in claim.rendered if r.document_type == DocumentType.CLAIM_FORM)
    page = load_document(scanned_dataset / form.file_path)
    assert page.source is TextSource.OCR
    assert page.mean_confidence > 0.85
    assert claim.claim_id in page.layout_text()
    assert classify_rules(page).document_type is DocumentType.CLAIM_FORM


def test_unsupported_file() -> None:
    with pytest.raises(UnsupportedDocumentError):
        load_bytes(b"hello", "notes.txt")


def test_classify_rules_on_every_document(digital_dataset: Path) -> None:
    for claim in load_claims(digital_dataset / "claims.jsonl")[:4]:
        for r in claim.rendered:
            result = classify_rules(load_document(digital_dataset / r.file_path))
            assert (result.document_type, result.method) == (r.document_type, "rules")


def test_classify_falls_back_to_llm() -> None:
    page = make_page("Receipt for services rendered\nAmount 1,200.00")
    assert classify_rules(page).document_type is None
    client = LLMClient()
    client.register(FakeProvider(script=['{"document_type": "hospital_bill"}']))
    result = classify_with_llm(page.layout_text(), client, "fake:m", ClaimBudget(5, 10_000))
    assert (result.document_type, result.method) == (DocumentType.HOSPITAL_BILL, "llm")
