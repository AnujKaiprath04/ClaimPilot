from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from claimpilot.agents.extract.consistency import check
from claimpilot.domain import Gender, SyntheticClaim


def test_clean_claims_raise_no_issues(digital_claims: list[SyntheticClaim]) -> None:
    for c in digital_claims:
        d = c.documents
        codes = {i.code for i in check(d.claim_form, d.hospital_bill, d.discharge_summary)}
        assert codes <= {"claimed_exceeds_bill", "claimed_below_bill"}, (c.claim_id, codes)


def test_detects_mismatches(digital_claims: list[SyntheticClaim]) -> None:
    d = digital_claims[0].documents
    form = d.claim_form.model_copy(
        update={
            "claimed_amount": d.hospital_bill.net_amount + Decimal(500),
            "patient": d.claim_form.patient.model_copy(
                update={
                    "name": "Somebody Else",
                    "gender": Gender.OTHER,
                    "date_of_birth": d.claim_form.patient.date_of_birth - timedelta(days=3650),
                }
            ),
        }
    )
    ds = d.discharge_summary.model_copy(
        update={"admission_date": d.discharge_summary.admission_date - timedelta(days=1)}
    )
    codes = {i.code for i in check(form, d.hospital_bill, ds)}
    assert {
        "patient_name_mismatch",
        "admission_date_mismatch",
        "claimed_exceeds_bill",
        "gender_mismatch",
        "age_mismatch",
    } <= codes


def test_partial_documents() -> None:
    assert check(None, None, None) == []
