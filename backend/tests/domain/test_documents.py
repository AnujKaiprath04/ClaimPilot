from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from claimpilot.domain import (
    BillCategory,
    BillLineItem,
    ClaimForm,
    DischargeSummary,
    Gender,
    Hospital,
    HospitalBill,
    Patient,
)

HOSPITAL = Hospital(
    hospital_id="TST",
    name="Test Hospital",
    city="Pune",
    state="Maharashtra",
    registration_number="MH/CEA/2020/00001",
    phone="020-1234567",
)


def _line(desc: str, qty: int, unit: str) -> BillLineItem:
    return BillLineItem(
        description=desc,
        category=BillCategory.PHARMACY,
        quantity=qty,
        unit_price=Decimal(unit),
        amount=Decimal(unit) * qty,
    )


def _bill(**overrides: object) -> HospitalBill:
    lines = (_line("Drug A", 2, "100"), _line("Drug B", 1, "50.50"))
    fields: dict[str, object] = {
        "bill_number": "TST/IP/25/00001",
        "hospital": HOSPITAL,
        "patient_name": "Test Person",
        "bill_date": date(2025, 5, 3),
        "admission_date": date(2025, 5, 1),
        "discharge_date": date(2025, 5, 3),
        "line_items": lines,
        "gross_amount": Decimal("250.50"),
        "net_amount": Decimal("250.50"),
    }
    fields.update(overrides)
    return HospitalBill.model_validate(fields)


def test_valid_bill_and_category_totals() -> None:
    bill = _bill()
    assert bill.total_for(BillCategory.PHARMACY) == Decimal("250.50")
    assert bill.total_for(BillCategory.ICU) == 0


def test_line_amount_must_equal_qty_times_rate() -> None:
    with pytest.raises(ValidationError, match="amount"):
        BillLineItem(
            description="X",
            category=BillCategory.MISC,
            quantity=2,
            unit_price=Decimal("10"),
            amount=Decimal("25"),
        )


def test_gross_must_match_lines_and_net_must_match_discount() -> None:
    with pytest.raises(ValidationError, match="gross_amount"):
        _bill(gross_amount=Decimal("999"), net_amount=Decimal("999"))
    with pytest.raises(ValidationError, match="net_amount"):
        _bill(discount=Decimal("10"))
    assert _bill(discount=Decimal("10.50"), net_amount=Decimal("240.00")).net_amount == 240


def test_discharge_before_admission_rejected() -> None:
    with pytest.raises(ValidationError):
        _bill(discharge_date=date(2025, 4, 30))


def test_claim_form_cannot_be_submitted_before_discharge() -> None:
    patient = Patient(
        name="Test Person",
        gender=Gender.MALE,
        date_of_birth=date(1990, 1, 1),
        phone="+91 9000000000",
        member_id="M1-01",
    )
    with pytest.raises(ValidationError, match="submitted"):
        ClaimForm(
            claim_number="CLM-1",
            policy_number="P-123456",
            patient=patient,
            hospital_name="Test Hospital",
            admission_date=date(2025, 5, 1),
            discharge_date=date(2025, 5, 3),
            diagnosis="Dengue",
            claimed_amount=Decimal("100"),
            submitted_on=date(2025, 5, 2),
        )


def _summary(icd: str) -> DischargeSummary:
    return DischargeSummary(
        hospital_name="Test Hospital",
        patient_name="Test Person",
        patient_age=40,
        patient_gender=Gender.FEMALE,
        admission_date=date(2025, 5, 1),
        discharge_date=date(2025, 5, 4),
        primary_diagnosis="Dengue fever",
        icd10_code=icd,
        treating_doctor="Dr. Test",
        clinical_summary="...",
        condition_at_discharge="Stable",
    )


def test_length_of_stay_and_icd_format() -> None:
    assert _summary("A90").length_of_stay == 3
    assert _summary("K35.80").icd10_code == "K35.80"
    with pytest.raises(ValidationError):
        _summary("dengue")
