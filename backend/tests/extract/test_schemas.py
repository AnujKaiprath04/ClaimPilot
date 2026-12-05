from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from claimpilot.agents.extract.fields import flatten_canonical
from claimpilot.agents.extract.schemas import (
    OUTPUT_MODELS,
    HospitalBillOut,
    hospital_id_for,
    parse_date,
    parse_money,
    to_domain,
    to_output,
)
from claimpilot.domain import DocumentType, SyntheticClaim


@pytest.mark.parametrize("text", ["2025-06-12", "12/06/2025", "12-Jun-2025", "12.06.2025"])
def test_parse_date_accepts_printed_styles(text: str) -> None:
    assert parse_date(text, "d") == date(2025, 6, 12)


def test_parse_date_rejects_garbage() -> None:
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        parse_date("June twelfth", "admission_date")
    with pytest.raises(ValueError, match="missing"):
        parse_date(None, "admission_date")


def test_parse_money() -> None:
    assert parse_money("Rs 1,23,456.50", "x") == Decimal("123456.50")
    assert parse_money(None, "x", default=Decimal(0)) == 0
    with pytest.raises(ValueError, match="not an amount"):
        parse_money("12.345", "x")


def test_hospital_id() -> None:
    assert hospital_id_for("MCH", "Marina Crest Hospital") == "MCH"
    assert hospital_id_for(None, "Marina Crest Hospital") == "MCH"


def test_round_trip_every_document(digital_claims: list[SyntheticClaim]) -> None:
    for claim in digital_claims:
        for doc_type in DocumentType:
            doc = getattr(claim.documents, doc_type.value)
            out = to_output(doc)
            reparsed = OUTPUT_MODELS[doc_type].model_validate_json(out.model_dump_json())
            back = to_domain(reparsed)
            labelled = flatten_canonical(doc_type, doc)
            assert flatten_canonical(doc_type, back) == labelled


def test_arithmetic_errors_are_caught(digital_claims: list[SyntheticClaim]) -> None:
    bill = to_output(digital_claims[0].documents.hospital_bill)
    assert isinstance(bill, HospitalBillOut)
    wrong = bill.model_copy(update={"gross_amount": "1.00"})
    with pytest.raises(ValidationError, match="gross_amount"):
        to_domain(wrong)


def test_llm_schemas_are_strict_objects() -> None:
    for model in OUTPUT_MODELS.values():
        schema = model.model_json_schema()
        assert schema["additionalProperties"] is False
        assert set(schema["required"]) == set(schema["properties"])
