"""Cross-document checks on extracted content.

These do not fail extraction. They are evidence for the fraud and decision
agents and are shown to the reviewer ("bill dates differ from discharge summary").
"""

from __future__ import annotations

from datetime import date
from difflib import SequenceMatcher

from claimpilot.agents.extract.models import ConsistencyIssue
from claimpilot.domain import ClaimForm, DischargeSummary, HospitalBill

NAME_MIN_SIMILARITY = 0.85


def _same_name(a: str, b: str) -> bool:
    na, nb = " ".join(a.casefold().split()), " ".join(b.casefold().split())
    return na == nb or SequenceMatcher(None, na, nb).ratio() >= NAME_MIN_SIMILARITY


def _age_on(dob: date, day: date) -> int:
    return day.year - dob.year - ((day.month, day.day) < (dob.month, dob.day))


def check(
    form: ClaimForm | None, bill: HospitalBill | None, ds: DischargeSummary | None
) -> list[ConsistencyIssue]:
    issues: list[ConsistencyIssue] = []

    def add(code: str, message: str, *paths: str) -> None:
        issues.append(ConsistencyIssue(code=code, severity="warning", message=message, paths=paths))

    names = {
        "claim_form.patient.name": form.patient.name if form else None,
        "hospital_bill.patient_name": bill.patient_name if bill else None,
        "discharge_summary.patient_name": ds.patient_name if ds else None,
    }
    present = [(p, n) for p, n in names.items() if n]
    for p, n in present[1:]:
        if not _same_name(present[0][1], n):
            add(
                "patient_name_mismatch", "Patient name differs between documents.", present[0][0], p
            )

    for attr in ("admission_date", "discharge_date"):
        dated = [
            (f"{k}.{attr}", getattr(d, attr))
            for k, d in (("claim_form", form), ("hospital_bill", bill), ("discharge_summary", ds))
            if d
        ]
        if len({v for _, v in dated}) > 1:
            add(
                f"{attr}_mismatch",
                f"{attr.replace('_', ' ').capitalize()} differs between documents.",
                *(p for p, _ in dated),
            )

    hospitals = [
        (p, n)
        for p, n in (
            ("claim_form.hospital_name", form.hospital_name if form else None),
            ("hospital_bill.hospital.name", bill.hospital.name if bill else None),
            ("discharge_summary.hospital_name", ds.hospital_name if ds else None),
        )
        if n
    ]
    for p, n in hospitals[1:]:
        if not _same_name(hospitals[0][1], n):
            add("hospital_mismatch", "Hospital name differs between documents.", hospitals[0][0], p)

    if form and bill and form.claimed_amount != bill.net_amount:
        code = (
            "claimed_exceeds_bill"
            if form.claimed_amount > bill.net_amount
            else "claimed_below_bill"
        )
        add(
            code,
            f"Claimed Rs {form.claimed_amount} but the bill's net amount is Rs {bill.net_amount}.",
            "claim_form.claimed_amount",
            "hospital_bill.net_amount",
        )

    if form and ds:
        if form.patient.gender != ds.patient_gender:
            add(
                "gender_mismatch",
                "Gender on the claim form differs from the discharge summary.",
                "claim_form.patient.gender",
                "discharge_summary.patient_gender",
            )
        expected = _age_on(form.patient.date_of_birth, ds.admission_date)
        if abs(expected - ds.patient_age) > 1:
            add(
                "age_mismatch",
                f"Discharge summary age {ds.patient_age} does not match date of "
                f"birth (expected about {expected}).",
                "claim_form.patient.date_of_birth",
                "discharge_summary.patient_age",
            )

    if bill and bill.bill_date < bill.discharge_date:
        add(
            "bill_before_discharge",
            "Final bill is dated before discharge.",
            "hospital_bill.bill_date",
            "hospital_bill.discharge_date",
        )
    return issues
