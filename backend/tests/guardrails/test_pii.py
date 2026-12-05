from __future__ import annotations

import io
import re
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from claimgen.dataset import load_claims
from claimpilot.documents import load_document
from claimpilot.guardrails.pii import (
    PIIKind,
    PIILeakError,
    PIIVault,
    assert_no_leak,
    detect,
    mask_page,
)
from tests.helpers import make_page

FORM = """
HEALTH INSURANCE CLAIM FORM | CLM-2026-00001
Policy number | AS/ARN/2021/00000042
Insured member ID | M000042-01
Name of patient | Vaishnavi Chaudhari
Date of birth (DD/MM/YYYY) | 09/12/2001
Mobile number | +91 8255164255
Name of hospital | Marina Crest Hospital
"""
SUMMARY = """
Marina Crest Hospital
Chennai, Tamil Nadu | Tel: 0313-5495786
Patient Name: | Vaishnavi Chaudhari | Age: | 23 Years
Vaishnavi Chaudhari was admitted with colicky flank pain.
Dr. Abhimanyu Chander
"""


def test_masks_each_kind_with_stable_tokens() -> None:
    vault = PIIVault()
    masked = mask_page(make_page(FORM), vault)
    assert "Policy number | [POLICY_1]" in masked.text
    assert "Insured member ID | [MEMBER_1]" in masked.text
    assert "Name of patient | [PERSON_1]" in masked.text
    assert "[DOB_1]" in masked.text and "[PHONE_1]" in masked.text
    assert "Marina Crest Hospital" in masked.text, "hospital names are not personal data"
    assert "CLM-2026-00001" in masked.text

    summary = mask_page(make_page(SUMMARY), vault)
    assert "Patient Name: | [PERSON_1]" in summary.text, "same person, same token"
    assert "[PERSON_1] was admitted" in summary.text, "learned name masked in free text"
    assert "Dr. [PERSON_2]" in summary.text
    assert "Tel: [PHONE_2]" in summary.text
    assert "23 Years" in summary.text


def test_unmask_and_remask_round_trip() -> None:
    vault = PIIVault()
    mask_page(make_page(FORM), vault)
    assert vault.unmask("[PERSON_1] / PHONE_1 / [MEMBER_1]") == (
        "Vaishnavi Chaudhari / +91 8255164255 / M000042-01"
    )
    assert vault.unmask("[PERSON_9]") == "[PERSON_9]", "unknown tokens are left alone"
    assert vault.remask("bad name vaishnavi chaudhari") == "bad name [PERSON_1]"
    assert len(vault) == 5


def test_phone_tokens_ignore_formatting() -> None:
    vault = PIIVault()
    assert vault.token_for(PIIKind.PHONE, "+91 98765 43210") == vault.token_for(
        PIIKind.PHONE, "9876543210"
    )


def test_known_values_are_masked_without_labels() -> None:
    page = make_page("Claim raised by Ravi Menon on behalf of his mother")
    vault = PIIVault()
    masked = mask_page(page, vault, known=[(PIIKind.PERSON, "Ravi Menon")])
    assert masked.text == "Claim raised by [PERSON_1] on behalf of his mother"


def test_label_value_stops_at_next_column() -> None:
    spans = detect(
        make_page("Patient Name: | Asha Rao | Date of Admission: 12-Jun-2025"), PIIVault()
    )
    assert [(s.kind, s.words) for s in spans] == [(PIIKind.PERSON, (2, 3))]


def test_residual_check_fails_closed() -> None:
    vault = PIIVault()
    with pytest.raises(PIILeakError, match="PHONE"):
        assert_no_leak("call 9876543210", vault)
    vault.token_for(PIIKind.PERSON, "Asha Rao")
    with pytest.raises(PIILeakError, match="name"):
        assert_no_leak("seen by asha rao", vault)
    assert_no_leak("Rasha Raomond", vault)  # word boundaries respected


def test_redacted_image_covers_pii(digital_dataset: Path) -> None:
    claim = load_claims(digital_dataset / "claims.jsonl")[0]
    form = next(r for r in claim.rendered if r.document_type == "claim_form")
    page = load_document(digital_dataset / form.file_path, render=True)
    masked = mask_page(page, PIIVault())
    assert page.image is not None and masked.image is not None
    before = np.asarray(Image.open(io.BytesIO(page.image)).convert("L"), dtype=float)
    after = np.asarray(Image.open(io.BytesIO(masked.image)).convert("L"), dtype=float)
    name_box = next(f.bbox for f in claim.fields if f.path == "claim_form.patient.name")
    h, w = before.shape
    ys = slice(int(name_box.y0 * h), int(name_box.y1 * h))
    xs = slice(int(name_box.x0 * w), int(name_box.x1 * w))
    assert np.abs(before[ys, xs] - after[ys, xs]).mean() > 10, "name region was painted over"


def test_no_pii_survives_on_generated_documents(digital_dataset: Path) -> None:
    for claim in load_claims(digital_dataset / "claims.jsonl"):
        vault = PIIVault()
        d = claim.documents
        secrets = [
            d.claim_form.patient.name,
            d.claim_form.patient.member_id,
            d.claim_form.policy_number,
            d.discharge_summary.treating_doctor[4:],
            re.sub(r"\D", "", d.claim_form.patient.phone)[-10:],
        ]
        for r in claim.rendered:
            text = mask_page(load_document(digital_dataset / r.file_path), vault).text
            flat, digits = text.casefold(), re.sub(r"\D", "", text)
            for s in secrets:
                assert (s not in digits) if s.isdigit() else (s.casefold() not in flat), (
                    claim.claim_id,
                    r.document_type,
                    s,
                )
