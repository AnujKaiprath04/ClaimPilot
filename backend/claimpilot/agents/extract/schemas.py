"""What the LLM returns, and how it becomes a domain document.

The LLM-facing models are deliberately flat and loose (strings for dates and
amounts, every field required but nullable) so that any provider's JSON mode
can fill them. Strictness lives in `to_domain`: it parses dates and amounts and
builds the frozen domain models, whose validators check arithmetic (line
amount = qty x rate, gross = sum of lines, net = gross - discount) and dates.
A failure there is sent back to the LLM as a correction request.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Literal, TypeVar

from pydantic import BaseModel, ConfigDict

from claimpilot.domain import (
    BillCategory,
    BillLineItem,
    ClaimForm,
    DischargeSummary,
    DocumentType,
    Gender,
    Hospital,
    HospitalBill,
    Patient,
)
from claimpilot.guardrails.pii import PIIVault

DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%d-%b-%Y", "%d.%m.%Y", "%d-%m-%Y", "%d %b %Y")
MONEY_RE = re.compile(r"^\d+(\.\d{1,2})?$")

GenderLit = Literal["male", "female", "other"]
CategoryLit = Literal[
    "room_rent",
    "icu",
    "nursing",
    "consultation",
    "investigations",
    "pharmacy",
    "consumables",
    "procedure",
    "ot_charges",
    "implants",
    "misc",
]


class LLMModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ClaimFormOut(LLMModel):
    claim_number: str | None
    policy_number: str | None
    member_id: str | None
    patient_name: str | None
    patient_gender: GenderLit | None
    patient_date_of_birth: str | None
    patient_phone: str | None
    hospital_name: str | None
    admission_date: str | None
    discharge_date: str | None
    diagnosis: str | None
    is_accident: bool | None
    claimed_amount: str | None
    submitted_on: str | None


class LineItemOut(LLMModel):
    description: str
    category: CategoryLit
    quantity: int
    unit_price: str
    amount: str


class HospitalBillOut(LLMModel):
    bill_number: str | None
    hospital_name: str | None
    hospital_code: str | None
    hospital_city: str | None
    hospital_state: str | None
    hospital_registration_number: str | None
    hospital_phone: str | None
    patient_name: str | None
    bill_date: str | None
    admission_date: str | None
    discharge_date: str | None
    line_items: list[LineItemOut]
    gross_amount: str | None
    discount: str | None
    net_amount: str | None


class DischargeSummaryOut(LLMModel):
    hospital_name: str | None
    patient_name: str | None
    patient_age: int | None
    patient_gender: GenderLit | None
    admission_date: str | None
    discharge_date: str | None
    primary_diagnosis: str | None
    icd10_code: str | None
    procedures: list[str]
    treating_doctor: str | None
    clinical_summary: str | None
    condition_at_discharge: str | None


LLMOut = ClaimFormOut | HospitalBillOut | DischargeSummaryOut
DomainDoc = ClaimForm | HospitalBill | DischargeSummary
M = TypeVar("M", bound=BaseModel)

OUTPUT_MODELS: dict[DocumentType, type[LLMModel]] = {
    DocumentType.CLAIM_FORM: ClaimFormOut,
    DocumentType.HOSPITAL_BILL: HospitalBillOut,
    DocumentType.DISCHARGE_SUMMARY: DischargeSummaryOut,
}


def parse_date(value: str | None, field: str) -> date:
    if not value:
        raise ValueError(f"{field}: missing date")
    text = value.strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()  # noqa: DTZ007 - calendar dates
        except ValueError:
            continue
    raise ValueError(f"{field}: unrecognised date {text!r}, expected YYYY-MM-DD")


def parse_money(value: str | None, field: str, *, default: Decimal | None = None) -> Decimal:
    if value is None or not value.strip():
        if default is not None:
            return default
        raise ValueError(f"{field}: missing amount")
    text = re.sub(r"(?i)rs\.?|inr|₹|,|\s", "", value)
    if not MONEY_RE.match(text):
        raise ValueError(f"{field}: {value!r} is not an amount like 1234.50")
    try:
        return Decimal(text)
    except InvalidOperation as e:  # pragma: no cover - regex already guards
        raise ValueError(f"{field}: {value!r} is not an amount") from e


def _req(value: str | None, field: str) -> str:
    if value is None or not value.strip():
        raise ValueError(f"{field}: missing")
    return value.strip()


def _unmask_any(obj: Any, vault: PIIVault) -> Any:
    if isinstance(obj, str):
        return vault.unmask(obj)
    if isinstance(obj, list):
        return [_unmask_any(o, vault) for o in obj]
    if isinstance(obj, dict):
        return {k: _unmask_any(v, vault) for k, v in obj.items()}
    return obj


def unmask_model(model: M, vault: PIIVault) -> M:
    """A copy of an LLM output with every PII token replaced by the real value."""
    return type(model).model_validate(_unmask_any(model.model_dump(), vault))


def hospital_id_for(code: str | None, name: str) -> str:
    if code and re.fullmatch(r"[A-Z]{2,6}", code.strip()):
        return code.strip()
    return "".join(w[0] for w in re.findall(r"[A-Za-z]+", name) if w[0].isupper())[:6] or "UNK"


def claim_form_to_domain(o: ClaimFormOut) -> ClaimForm:
    return ClaimForm(
        claim_number=_req(o.claim_number, "claim_number"),
        policy_number=_req(o.policy_number, "policy_number"),
        patient=Patient(
            name=_req(o.patient_name, "patient_name"),
            gender=Gender(_req(o.patient_gender, "patient_gender")),
            date_of_birth=parse_date(o.patient_date_of_birth, "patient_date_of_birth"),
            phone=_req(o.patient_phone, "patient_phone"),
            member_id=_req(o.member_id, "member_id"),
        ),
        hospital_name=_req(o.hospital_name, "hospital_name"),
        admission_date=parse_date(o.admission_date, "admission_date"),
        discharge_date=parse_date(o.discharge_date, "discharge_date"),
        diagnosis=_req(o.diagnosis, "diagnosis"),
        claimed_amount=parse_money(o.claimed_amount, "claimed_amount"),
        is_accident=bool(o.is_accident),
        submitted_on=parse_date(o.submitted_on, "submitted_on"),
    )


def hospital_bill_to_domain(o: HospitalBillOut) -> HospitalBill:
    name = _req(o.hospital_name, "hospital_name")
    items = tuple(
        BillLineItem(
            description=li.description,
            category=BillCategory(li.category),
            quantity=li.quantity,
            unit_price=parse_money(li.unit_price, f"line_items[{i}].unit_price"),
            amount=parse_money(li.amount, f"line_items[{i}].amount"),
        )
        for i, li in enumerate(o.line_items)
    )
    return HospitalBill(
        bill_number=_req(o.bill_number, "bill_number"),
        hospital=Hospital(
            hospital_id=hospital_id_for(o.hospital_code, name),
            name=name,
            city=o.hospital_city or "",
            state=o.hospital_state or "",
            registration_number=o.hospital_registration_number or "",
            phone=o.hospital_phone or "",
        ),
        patient_name=_req(o.patient_name, "patient_name"),
        bill_date=parse_date(o.bill_date, "bill_date"),
        admission_date=parse_date(o.admission_date, "admission_date"),
        discharge_date=parse_date(o.discharge_date, "discharge_date"),
        line_items=items,
        gross_amount=parse_money(o.gross_amount, "gross_amount"),
        discount=parse_money(o.discount, "discount", default=Decimal("0")),
        net_amount=parse_money(o.net_amount, "net_amount"),
    )


def discharge_summary_to_domain(o: DischargeSummaryOut) -> DischargeSummary:
    if o.patient_age is None:
        raise ValueError("patient_age: missing")
    return DischargeSummary(
        hospital_name=_req(o.hospital_name, "hospital_name"),
        patient_name=_req(o.patient_name, "patient_name"),
        patient_age=o.patient_age,
        patient_gender=Gender(_req(o.patient_gender, "patient_gender")),
        admission_date=parse_date(o.admission_date, "admission_date"),
        discharge_date=parse_date(o.discharge_date, "discharge_date"),
        primary_diagnosis=_req(o.primary_diagnosis, "primary_diagnosis"),
        icd10_code=_req(o.icd10_code, "icd10_code").removeprefix("ICD-10:").strip(),
        procedures=tuple(p.strip() for p in o.procedures if p.strip()),
        treating_doctor=_req(o.treating_doctor, "treating_doctor"),
        clinical_summary=o.clinical_summary or "",
        condition_at_discharge=_req(o.condition_at_discharge, "condition_at_discharge"),
    )


def to_domain(output: BaseModel) -> DomainDoc:
    if isinstance(output, ClaimFormOut):
        return claim_form_to_domain(output)
    if isinstance(output, HospitalBillOut):
        return hospital_bill_to_domain(output)
    if isinstance(output, DischargeSummaryOut):
        return discharge_summary_to_domain(output)
    raise TypeError(f"unexpected output model {type(output).__name__}")


def to_output(doc: DomainDoc) -> LLMModel:
    """The ideal LLM answer for a domain document (used by tests and the oracle eval)."""
    if isinstance(doc, ClaimForm):
        p = doc.patient
        return ClaimFormOut(
            claim_number=doc.claim_number,
            policy_number=doc.policy_number,
            member_id=p.member_id,
            patient_name=p.name,
            patient_gender=p.gender.value,
            patient_date_of_birth=p.date_of_birth.isoformat(),
            patient_phone=p.phone,
            hospital_name=doc.hospital_name,
            admission_date=doc.admission_date.isoformat(),
            discharge_date=doc.discharge_date.isoformat(),
            diagnosis=doc.diagnosis,
            is_accident=doc.is_accident,
            claimed_amount=f"{doc.claimed_amount:.2f}",
            submitted_on=doc.submitted_on.isoformat(),
        )
    if isinstance(doc, HospitalBill):
        h = doc.hospital
        return HospitalBillOut(
            bill_number=doc.bill_number,
            hospital_name=h.name,
            hospital_code=h.hospital_id,
            hospital_city=h.city,
            hospital_state=h.state,
            hospital_registration_number=h.registration_number,
            hospital_phone=h.phone,
            patient_name=doc.patient_name,
            bill_date=doc.bill_date.isoformat(),
            admission_date=doc.admission_date.isoformat(),
            discharge_date=doc.discharge_date.isoformat(),
            line_items=[
                LineItemOut(
                    description=li.description,
                    category=li.category.value,
                    quantity=li.quantity,
                    unit_price=f"{li.unit_price:.2f}",
                    amount=f"{li.amount:.2f}",
                )
                for li in doc.line_items
            ],
            gross_amount=f"{doc.gross_amount:.2f}",
            discount=f"{doc.discount:.2f}",
            net_amount=f"{doc.net_amount:.2f}",
        )
    return DischargeSummaryOut(
        hospital_name=doc.hospital_name,
        patient_name=doc.patient_name,
        patient_age=doc.patient_age,
        patient_gender=doc.patient_gender.value,
        admission_date=doc.admission_date.isoformat(),
        discharge_date=doc.discharge_date.isoformat(),
        primary_diagnosis=doc.primary_diagnosis,
        icd10_code=doc.icd10_code,
        procedures=list(doc.procedures),
        treating_doctor=doc.treating_doctor,
        clinical_summary=doc.clinical_summary,
        condition_at_discharge=doc.condition_at_discharge,
    )
