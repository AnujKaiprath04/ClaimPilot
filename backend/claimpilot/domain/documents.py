"""Structured content of the three claim documents.

These are the target schemas for the extraction agent (Phase 2): whatever the
LLM reads from a PDF must validate against these models.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Self

from pydantic import Field, model_validator

from claimpilot.domain.common import DomainModel, Gender, Money

ICD10_PATTERN = r"^[A-Z][0-9]{2}(\.[0-9A-Z]{1,4})?$"


class Patient(DomainModel):
    name: str = Field(min_length=2)
    gender: Gender
    date_of_birth: date
    phone: str
    member_id: str


class Hospital(DomainModel):
    hospital_id: str
    name: str
    city: str
    state: str
    registration_number: str
    phone: str


def _check_stay(admission: date, discharge: date) -> None:
    if discharge < admission:
        raise ValueError("discharge_date cannot be before admission_date")


class ClaimForm(DomainModel):
    """Part A of the reimbursement claim form, filled by the insured."""

    claim_number: str
    policy_number: str
    patient: Patient
    hospital_name: str
    admission_date: date
    discharge_date: date
    diagnosis: str
    claimed_amount: Money
    is_accident: bool = False
    submitted_on: date

    @model_validator(mode="after")
    def _check_dates(self) -> Self:
        _check_stay(self.admission_date, self.discharge_date)
        if self.submitted_on < self.discharge_date:
            raise ValueError("claim cannot be submitted before discharge")
        return self


class BillCategory(StrEnum):
    ROOM_RENT = "room_rent"
    ICU = "icu"
    NURSING = "nursing"
    CONSULTATION = "consultation"
    INVESTIGATIONS = "investigations"
    PHARMACY = "pharmacy"
    CONSUMABLES = "consumables"
    PROCEDURE = "procedure"
    OT_CHARGES = "ot_charges"
    IMPLANTS = "implants"
    MISC = "misc"


class BillLineItem(DomainModel):
    description: str
    category: BillCategory
    quantity: int = Field(ge=1)
    unit_price: Money
    amount: Money

    @model_validator(mode="after")
    def _check_amount(self) -> Self:
        if self.amount != self.unit_price * self.quantity:
            raise ValueError(
                f"line '{self.description}': amount {self.amount} "
                f"!= {self.quantity} x {self.unit_price}"
            )
        return self


class HospitalBill(DomainModel):
    bill_number: str
    hospital: Hospital
    patient_name: str
    bill_date: date
    admission_date: date
    discharge_date: date
    line_items: tuple[BillLineItem, ...] = Field(min_length=1)
    gross_amount: Money
    discount: Money = Decimal("0")
    net_amount: Money

    @model_validator(mode="after")
    def _check_totals(self) -> Self:
        _check_stay(self.admission_date, self.discharge_date)
        total = sum((li.amount for li in self.line_items), Decimal("0"))
        if total != self.gross_amount:
            raise ValueError(f"gross_amount {self.gross_amount} != sum of lines {total}")
        if self.net_amount != self.gross_amount - self.discount:
            raise ValueError("net_amount must equal gross_amount - discount")
        return self

    def total_for(self, category: BillCategory) -> Decimal:
        return sum((li.amount for li in self.line_items if li.category == category), Decimal("0"))


class DischargeSummary(DomainModel):
    hospital_name: str
    patient_name: str
    patient_age: int = Field(ge=0, le=120)
    patient_gender: Gender
    admission_date: date
    discharge_date: date
    primary_diagnosis: str
    icd10_code: str = Field(pattern=ICD10_PATTERN)
    procedures: tuple[str, ...] = ()
    treating_doctor: str
    clinical_summary: str
    condition_at_discharge: str

    @model_validator(mode="after")
    def _check_dates(self) -> Self:
        _check_stay(self.admission_date, self.discharge_date)
        return self

    @property
    def length_of_stay(self) -> int:
        """Nights in hospital. 0 means a day-care procedure."""
        return (self.discharge_date - self.admission_date).days


class ClaimDocuments(DomainModel):
    claim_form: ClaimForm
    hospital_bill: HospitalBill
    discharge_summary: DischargeSummary
