"""Page layouts for the three claim documents.

Bills and discharge summaries come in several hospital-specific styles
(header placement, column order, date format) so the extraction agent cannot
overfit to one template.
"""

from __future__ import annotations

from pathlib import Path

from reportlab.lib.colors import Color
from reportlab.lib.utils import simpleSplit

from claimgen.render.canvas import PAGE_H, PAGE_W, Align, LabelledCanvas
from claimgen.render.fmt import fmt_date, inr
from claimpilot.domain import (
    BillCategory,
    ClaimForm,
    DischargeSummary,
    DocumentType,
    FieldLabel,
    HospitalBill,
    Policy,
)

MARGIN = 42
LIGHT = Color(0.93, 0.94, 0.96)
BOLD = "Helvetica-Bold"


def _wrap(text: str, font_size: float, width: float) -> list[str]:
    lines: list[str] = simpleSplit(text, "Helvetica", font_size, width)
    return lines


# ---------------------------------------------------------------- claim form
FormRow = tuple[str, str, str, object]


def _claim_form_sections(form: ClaimForm) -> list[tuple[str, list[FormRow]]]:
    """(section title, [(label, printed text, field path, canonical value)])."""
    p = form.patient
    return [
        (
            "A. POLICY DETAILS",
            [
                ("Policy number", form.policy_number, "policy_number", form.policy_number),
                ("Insured member ID", p.member_id, "patient.member_id", p.member_id),
            ],
        ),
        (
            "B. DETAILS OF PATIENT",
            [
                ("Name of patient", p.name, "patient.name", p.name),
                ("Gender", p.gender.value.capitalize(), "patient.gender", p.gender.value),
                (
                    "Date of birth (DD/MM/YYYY)",
                    fmt_date(p.date_of_birth, 0),
                    "patient.date_of_birth",
                    p.date_of_birth,
                ),
                ("Mobile number", p.phone, "patient.phone", p.phone),
            ],
        ),
        (
            "C. DETAILS OF HOSPITALISATION",
            [
                ("Name of hospital", form.hospital_name, "hospital_name", form.hospital_name),
                (
                    "Date of admission",
                    fmt_date(form.admission_date, 0),
                    "admission_date",
                    form.admission_date,
                ),
                (
                    "Date of discharge",
                    fmt_date(form.discharge_date, 0),
                    "discharge_date",
                    form.discharge_date,
                ),
                ("Diagnosis", form.diagnosis, "diagnosis", form.diagnosis),
                (
                    "Injury due to accident?",
                    "Yes" if form.is_accident else "No",
                    "is_accident",
                    form.is_accident,
                ),
            ],
        ),
        (
            "D. CLAIM DETAILS",
            [
                (
                    "Total amount claimed (Rs)",
                    inr(form.claimed_amount),
                    "claimed_amount",
                    form.claimed_amount,
                ),
                (
                    "Date of submission",
                    fmt_date(form.submitted_on, 0),
                    "submitted_on",
                    form.submitted_on,
                ),
            ],
        ),
    ]


def render_claim_form(path: Path, form: ClaimForm, policy: Policy) -> list[FieldLabel]:
    cv = LabelledCanvas(path, DocumentType.CLAIM_FORM)
    y = PAGE_H - 56
    cv.text(MARGIN, y, policy.insurer_name, font=BOLD, size=15)
    cv.text(PAGE_W - MARGIN, y, "Claim intimation no.", size=7.5, align="right")
    cv.text(
        PAGE_W - MARGIN,
        y - 12,
        form.claim_number,
        font=BOLD,
        size=9.5,
        align="right",
        field="claim_form.claim_number",
    )
    y -= 20
    cv.text(MARGIN, y, "HEALTH INSURANCE CLAIM FORM - PART A", font=BOLD, size=11)
    y -= 13
    cv.text(MARGIN, y, f"{policy.terms.product_name} | To be filled in by the insured", size=8)
    y -= 10
    cv.line(MARGIN, y, PAGE_W - MARGIN, y, 1)

    label_w = 190
    box_x = MARGIN + label_w
    box_w = PAGE_W - MARGIN - box_x

    def section(title: str) -> None:
        nonlocal y
        y -= 26
        cv.rect(MARGIN, y - 4, PAGE_W - 2 * MARGIN, 16, fill=LIGHT)
        cv.text(MARGIN + 6, y + 1, title, font=BOLD, size=9)
        y -= 8

    def row(label: str, shown: str, field: str, value: object) -> None:
        nonlocal y
        y -= 22
        cv.text(MARGIN + 6, y + 4, label, size=8.5)
        cv.rect(box_x, y - 2, box_w, 17)
        cv.text(box_x + 6, y + 3, shown, size=9.5, field=field, value=value, max_width=box_w - 12)

    for title, rows in _claim_form_sections(form):
        section(title)
        for label, shown, field, value in rows:
            row(label, shown, f"claim_form.{field}", value)

    y -= 40
    decl = (
        "I hereby declare that the information furnished in this claim form is true and correct "
        "to the best of my knowledge and belief. I agree that any false or misleading "
        "information may result in rejection of the claim."
    )
    for ln in _wrap(decl, 8, PAGE_W - 2 * MARGIN):
        cv.text(MARGIN, y, ln, size=8)
        y -= 11
    y -= 30
    cv.line(PAGE_W - MARGIN - 170, y, PAGE_W - MARGIN, y)
    cv.text(PAGE_W - MARGIN, y - 11, "Signature of insured", size=8, align="right")
    return cv.finish()


# ---------------------------------------------------------------- hospital bill
def _hospital_header(cv: LabelledCanvas, bill: HospitalBill, style: int, name_field: str) -> float:
    h = bill.hospital
    y = PAGE_H - 56
    align: Align = ("center", "left", "right")[style % 3]
    x = {"center": PAGE_W / 2, "left": MARGIN, "right": PAGE_W - MARGIN}[align]
    if style == 1:
        cv.rect(MARGIN, y - 20, 34, 34, fill=LIGHT)
        cv.text(MARGIN + 17, y - 7, h.hospital_id, font=BOLD, size=10, align="center")
        x = MARGIN + 44
    cv.text(x, y, h.name, font=BOLD, size=15, align=align, field=name_field, value=h.name)
    cv.text(x, y - 14, f"{h.city}, {h.state}  |  Tel: {h.phone}", size=8, align=align)
    cv.text(x, y - 25, f"Regn. No.: {h.registration_number}", size=8, align=align)
    return y - 40


def _amount_columns(style: int) -> list[tuple[str, float, str]]:
    """(key, x position, header) for the bill table, varying by style."""
    right = PAGE_W - MARGIN
    if style == 0:
        return [
            ("sno", MARGIN + 4, "S.No"),
            ("desc", MARGIN + 34, "Particulars"),
            ("qty", right - 175, "Qty"),
            ("rate", right - 90, "Rate (Rs)"),
            ("amount", right - 4, "Amount (Rs)"),
        ]
    if style == 1:
        return [
            ("desc", MARGIN + 4, "Particulars"),
            ("qty", right - 175, "Units"),
            ("rate", right - 90, "Unit Price"),
            ("amount", right - 4, "Total"),
        ]
    return [
        ("sno", MARGIN + 4, "Code"),
        ("desc", MARGIN + 50, "Description"),
        ("rate", right - 150, "Rate"),
        ("qty", right - 95, "Qty"),
        ("amount", right - 4, "Amount"),
    ]


def render_bill(path: Path, bill: HospitalBill, style: int) -> list[FieldLabel]:
    cv = LabelledCanvas(path, DocumentType.HOSPITAL_BILL)
    y = _hospital_header(cv, bill, style, "hospital_bill.hospital.name")
    cv.line(MARGIN, y, PAGE_W - MARGIN, y, 1)
    y -= 20
    cv.text(
        PAGE_W / 2,
        y,
        ("FINAL INPATIENT BILL", "IN-PATIENT FINAL BILL", "HOSPITAL BILL CUM RECEIPT")[style],
        font=BOLD,
        size=12,
        align="center",
    )
    y -= 24

    info = [
        ("Bill No.", bill.bill_number, "hospital_bill.bill_number", bill.bill_number),
        ("Bill Date", fmt_date(bill.bill_date, style), "hospital_bill.bill_date", bill.bill_date),
        ("Patient Name", bill.patient_name, "hospital_bill.patient_name", bill.patient_name),
        (
            "Date of Admission",
            fmt_date(bill.admission_date, style),
            "hospital_bill.admission_date",
            bill.admission_date,
        ),
        (
            "Date of Discharge",
            fmt_date(bill.discharge_date, style),
            "hospital_bill.discharge_date",
            bill.discharge_date,
        ),
    ]
    col_x = (MARGIN, PAGE_W / 2 + 10)
    for i, (label, shown, field, value) in enumerate(info):
        cx = col_x[i % 2]
        cv.text(cx, y, f"{label}:", font=BOLD, size=8.5)
        cv.text(cx + 92, y, shown, size=9, field=field, value=value, max_width=PAGE_W / 2 - 110)
        if i % 2 == 1:
            y -= 15
    y -= 26

    cols = _amount_columns(style)
    cv.rect(MARGIN, y - 5, PAGE_W - 2 * MARGIN, 17, fill=LIGHT)
    for key, x, header in cols:
        cv.text(
            x,
            y,
            header,
            font=BOLD,
            size=8.5,
            align="right" if key in ("qty", "rate", "amount") else "left",
        )
    y -= 18
    desc_x = next(x for k, x, _ in cols if k == "desc")
    desc_w = min(x for k, x, _ in cols if k in ("qty", "rate")) - desc_x - 40

    current: BillCategory | None = None
    for i, li in enumerate(bill.line_items):
        if style == 1 and li.category != current:
            current = li.category
            cv.text(MARGIN + 4, y, li.category.value.replace("_", " ").upper(), font=BOLD, size=7.5)
            y -= 12
        p = f"hospital_bill.line_items[{i}]"
        for key, x, _ in cols:
            if key == "sno":
                cv.text(
                    x,
                    y,
                    f"{i + 1}" if style == 0 else f"{li.category.value[:3].upper()}{i + 1:02d}",
                    size=8.5,
                )
            elif key == "desc":
                cv.text(
                    x,
                    y,
                    li.description,
                    size=8.5,
                    field=f"{p}.description",
                    value=li.description,
                    max_width=desc_w,
                )
            elif key == "qty":
                cv.text(
                    x,
                    y,
                    str(li.quantity),
                    size=8.5,
                    align="right",
                    field=f"{p}.quantity",
                    value=li.quantity,
                )
            elif key == "rate":
                cv.text(
                    x,
                    y,
                    inr(li.unit_price),
                    size=8.5,
                    align="right",
                    field=f"{p}.unit_price",
                    value=li.unit_price,
                )
            else:
                cv.text(
                    x,
                    y,
                    inr(li.amount),
                    size=8.5,
                    align="right",
                    field=f"{p}.amount",
                    value=li.amount,
                )
        y -= 13
    cv.line(MARGIN, y + 6, PAGE_W - MARGIN, y + 6)
    y -= 12

    right = PAGE_W - MARGIN - 4
    totals = [
        ("Gross Amount", bill.gross_amount, "hospital_bill.gross_amount"),
        ("Less: Discount", bill.discount, "hospital_bill.discount"),
        ("Net Payable Amount", bill.net_amount, "hospital_bill.net_amount"),
    ]
    for label, amount, field in totals:
        font = BOLD if field.endswith("net_amount") else "Helvetica"
        cv.text(right - 120, y, label, font=font, size=9, align="right")
        cv.text(
            right, y, inr(amount), font=font, size=9.5, align="right", field=field, value=amount
        )
        y -= 15

    y -= 40
    cv.text(PAGE_W - MARGIN, y, "Authorised Signatory", size=8, align="right")
    cv.text(MARGIN, y, "This is a computer generated bill.", size=7.5)
    return cv.finish()


# ---------------------------------------------------------------- discharge summary
def render_discharge_summary(
    path: Path, ds: DischargeSummary, bill: HospitalBill, style: int
) -> list[FieldLabel]:
    cv = LabelledCanvas(path, DocumentType.DISCHARGE_SUMMARY)
    y = _hospital_header(cv, bill, style, "discharge_summary.hospital_name")
    cv.line(MARGIN, y, PAGE_W - MARGIN, y, 1)
    y -= 22
    cv.text(PAGE_W / 2, y, "DISCHARGE SUMMARY", font=BOLD, size=13, align="center")
    y -= 26

    grid = [
        ("Patient Name", ds.patient_name, "patient_name", ds.patient_name),
        ("Age", f"{ds.patient_age} Years", "patient_age", ds.patient_age),
        ("Sex", ds.patient_gender.value.capitalize(), "patient_gender", ds.patient_gender.value),
        ("IP No.", bill.bill_number.split("/")[-1], None, None),
        (
            "Date of Admission",
            fmt_date(ds.admission_date, style),
            "admission_date",
            ds.admission_date,
        ),
        (
            "Date of Discharge",
            fmt_date(ds.discharge_date, style),
            "discharge_date",
            ds.discharge_date,
        ),
    ]
    cv.rect(MARGIN, y - 3 * 16 + 8, PAGE_W - 2 * MARGIN, 3 * 16 + 4)
    col_x = (MARGIN + 8, PAGE_W / 2 + 8)
    for i, (label, shown, field, value) in enumerate(grid):
        cx = col_x[i % 2]
        cv.text(cx, y, f"{label}:", font=BOLD, size=8.5)
        cv.text(
            cx + 95,
            y,
            shown,
            size=9,
            field=f"discharge_summary.{field}" if field else None,
            value=value,
        )
        if i % 2 == 1:
            y -= 16
    y -= 22

    def heading(title: str) -> None:
        nonlocal y
        cv.text(MARGIN, y, title, font=BOLD, size=9.5)
        y -= 14

    heading("Final Diagnosis")
    cv.text(
        MARGIN + 10,
        y,
        ds.primary_diagnosis,
        size=9.5,
        field="discharge_summary.primary_diagnosis",
        value=ds.primary_diagnosis,
    )
    y -= 14
    cv.text(MARGIN + 10, y, "ICD-10:", size=9)
    cv.text(
        MARGIN + 50,
        y,
        ds.icd10_code,
        size=9.5,
        field="discharge_summary.icd10_code",
        value=ds.icd10_code,
    )
    y -= 22
    heading("Procedure(s) Performed")
    if ds.procedures:
        for i, proc in enumerate(ds.procedures):
            cv.text(
                MARGIN + 10,
                y,
                proc,
                size=9.5,
                field=f"discharge_summary.procedures[{i}]",
                value=proc,
            )
            y -= 14
    else:
        cv.text(MARGIN + 10, y, "Nil (medical management)", size=9.5)
        y -= 14
    y -= 8
    heading("Clinical Summary and Course in Hospital")
    for ln in _wrap(ds.clinical_summary, 9, PAGE_W - 2 * MARGIN - 10):
        cv.text(MARGIN + 10, y, ln, size=9)
        y -= 12
    y -= 10
    heading("Condition at Discharge")
    cv.text(
        MARGIN + 10,
        y,
        ds.condition_at_discharge,
        size=9.5,
        field="discharge_summary.condition_at_discharge",
        value=ds.condition_at_discharge,
    )
    y -= 22
    heading("Advice on Discharge")
    for ln in (
        "Continue medications as prescribed.",
        "Review in OPD after 7 days or earlier if symptoms recur.",
        "Diet and activity as advised.",
    ):
        cv.text(MARGIN + 10, y, f"- {ln}", size=9)
        y -= 12

    y -= 48
    cv.text(
        PAGE_W - MARGIN,
        y,
        ds.treating_doctor,
        font=BOLD,
        size=9.5,
        align="right",
        field="discharge_summary.treating_doctor",
        value=ds.treating_doctor,
    )
    cv.text(
        PAGE_W - MARGIN,
        y - 12,
        "Consultant, Department of Medicine / Surgery",
        size=8,
        align="right",
    )
    return cv.finish()
