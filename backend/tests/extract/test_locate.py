from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

from claimpilot.agents.extract.fields import flatten
from claimpilot.agents.extract.locate import MatchKind, locate, printed_variants
from claimpilot.documents import load_document
from claimpilot.domain import SyntheticClaim
from tests.helpers import make_page


def test_printed_variants() -> None:
    assert ["12-Jun-2025"] in printed_variants("x.bill_date", date(2025, 6, 12))
    assert ["1,23,456.00"] in printed_variants("x.amount", Decimal("123456"))
    assert printed_variants("x.is_accident", False) == [["no"]]
    assert printed_variants("x.patient_age", 41)[0] == ["41", "Years"]


def test_same_value_resolved_by_label() -> None:
    page = make_page("Date of Admission: | 12-Jun-2025 | Date of Discharge: | 12-Jun-2025")
    locs = locate(
        page,
        [
            ("discharge_summary.admission_date", date(2025, 6, 12)),
            ("discharge_summary.discharge_date", date(2025, 6, 12)),
        ],
    )
    adm, dis = locs["discharge_summary.admission_date"], locs["discharge_summary.discharge_date"]
    assert adm and dis and adm.bbox.x0 < dis.bbox.x0


def test_row_fields_stay_on_their_row() -> None:
    page = make_page("1 | CT KUB | 1 | 1,600.00 | 1,600.00\n2 | Urine | 2 | 1,600.00 | 3,200.00")
    p = "hospital_bill.line_items[0]"
    locs = locate(
        page,
        [
            (f"{p}.description", "CT KUB"),
            (f"{p}.quantity", 1),
            (f"{p}.unit_price", Decimal(1600)),
            (f"{p}.amount", Decimal(1600)),
        ],
    )
    qty, rate, amount = (locs[f"{p}.{k}"] for k in ("quantity", "unit_price", "amount"))
    assert qty and rate and amount
    assert qty.bbox.x0 > locs[f"{p}.description"].bbox.x1  # type: ignore[union-attr]
    assert rate.bbox.x0 < amount.bbox.x0
    assert {qty.bbox.y0, rate.bbox.y0, amount.bbox.y0} == {qty.bbox.y0}


def test_fuzzy_and_partial_matches() -> None:
    page = make_page("Final Diagnosis | Plasmodlum vivax malaria\nICD-10:B51.9")
    locs = locate(
        page, [("ds.primary_diagnosis", "Plasmodium vivax malaria"), ("ds.icd10_code", "B51.9")]
    )
    diag, icd = locs["ds.primary_diagnosis"], locs["ds.icd10_code"]
    assert diag and diag.kind is MatchKind.FUZZY and 0.9 < diag.score < 1
    assert icd and icd.kind is MatchKind.PARTIAL


def test_boxes_match_generator_labels(
    digital_dataset: Path, digital_claims: list[SyntheticClaim]
) -> None:
    total = hits = 0
    for claim in digital_claims:
        for r in claim.rendered:
            page = load_document(digital_dataset / r.file_path)
            locs = locate(
                page, flatten(r.document_type, getattr(claim.documents, r.document_type.value))
            )
            for label in (f for f in claim.fields if f.document == r.document_type):
                loc = locs.get(label.path)
                total += 1
                hits += bool(loc and loc.bbox.iou(label.bbox) >= 0.5)
    assert hits / total >= 0.99, f"{hits}/{total}"
