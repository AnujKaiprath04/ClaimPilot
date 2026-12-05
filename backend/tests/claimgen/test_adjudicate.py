"""The ground-truth rules engine, checked against hand-computed amounts."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest

from claimgen.adjudicate import adjudicate
from claimgen.builder import ClaimBuilder, add_months
from claimgen.catalog import CONDITIONS_BY_KEY
from claimgen.scenarios import Scenario
from claimpilot.domain import BillCategory, BillLineItem, Decision, ReasonCode

EXPECTED = {
    Scenario.CLEAN: Decision.APPROVE,
    Scenario.ROOM_RENT_EXCESS: Decision.PARTIAL,
    Scenario.NON_PAYABLES: Decision.PARTIAL,
    Scenario.CATARACT_SUBLIMIT: Decision.PARTIAL,
    Scenario.ICU_EXCESS: Decision.PARTIAL,
    Scenario.INITIAL_WAITING: Decision.REJECT,
    Scenario.SPECIFIC_WAITING: Decision.REJECT,
    Scenario.PED_WAITING: Decision.REJECT,
    Scenario.FRAUD_INFLATED: Decision.REJECT,
    Scenario.FRAUD_EARLY_POLICY: Decision.REJECT,
    Scenario.FRAUD_UNUSUAL_LOS: Decision.REJECT,
}
EXPECTED_REASON = {
    Scenario.ROOM_RENT_EXCESS: ReasonCode.ROOM_RENT_LIMIT,
    Scenario.NON_PAYABLES: ReasonCode.NON_PAYABLE_ITEMS,
    Scenario.CATARACT_SUBLIMIT: ReasonCode.CATARACT_LIMIT,
    Scenario.ICU_EXCESS: ReasonCode.ICU_LIMIT,
    Scenario.INITIAL_WAITING: ReasonCode.INITIAL_WAITING_PERIOD,
    Scenario.SPECIFIC_WAITING: ReasonCode.SPECIFIC_DISEASE_WAITING,
    Scenario.PED_WAITING: ReasonCode.PRE_EXISTING_DISEASE_WAITING,
    Scenario.FRAUD_INFLATED: ReasonCode.FRAUD_SUSPECTED,
}


@pytest.mark.parametrize("scenario", list(EXPECTED))
def test_each_scenario_yields_its_decision(builder: ClaimBuilder, scenario: Scenario) -> None:
    for _ in range(15):
        d = builder.build(scenario)
        result = adjudicate(d.policy, d.member_id, d.condition, d.documents, is_fraud=d.is_fraud)
        assert result.decision == EXPECTED[scenario], d.documents.claim_form
        codes = {r.code for r in result.reasons}
        if scenario in EXPECTED_REASON:
            assert EXPECTED_REASON[scenario] in codes
        assert all(r.clause_ref for r in result.reasons), "every reason must cite a clause"
        assert result.payable <= d.documents.claim_form.claimed_amount


def _line(desc: str, cat: BillCategory, qty: int, unit: int) -> BillLineItem:
    return BillLineItem(
        description=desc,
        category=cat,
        quantity=qty,
        unit_price=Decimal(unit),
        amount=Decimal(unit) * qty,
    )


def test_room_rent_proportionate_deduction_and_copay(builder: ClaimBuilder) -> None:
    """SI 2L -> room limit Rs 4,000/day. Room at Rs 8,000 halves associated charges
    (nursing, visits, surgery, OT) but not pharmacy or investigations."""
    d = builder.build(Scenario.CLEAN)
    lines = (
        _line("Single private room charges", BillCategory.ROOM_RENT, 2, 8000),  # 16000 -> 8000
        _line("Nursing charges", BillCategory.NURSING, 2, 1000),  # 2000 -> 1000
        _line("Surgeon fee - X", BillCategory.PROCEDURE, 1, 30000),  # 30000 -> 15000
        _line("Complete Blood Count", BillCategory.INVESTIGATIONS, 1, 500),  # 500 (no cut)
        _line("Inj. Ceftriaxone 1 g", BillCategory.PHARMACY, 4, 100),  # 400 (no cut)
        _line("Admission kit", BillCategory.CONSUMABLES, 1, 750),  # non-payable
    )
    gross = sum((li.amount for li in lines), Decimal(0))
    bill = d.documents.hospital_bill.model_copy(
        update={"line_items": lines, "gross_amount": gross, "net_amount": gross}
    )
    policy = d.policy.model_copy(update={"sum_insured": Decimal("200000")})
    docs = d.documents.model_copy(update={"hospital_bill": bill})
    result = adjudicate(policy, d.member_id, CONDITIONS_BY_KEY["dengue"], docs, is_fraud=False)

    admissible = Decimal("8000") + 1000 + 15000 + 500 + 400  # 24900
    assert result.decision == Decision.PARTIAL
    assert result.payable == admissible - admissible * Decimal("0.05")  # 23655.00
    deducted = {r.code: r.amount_deducted for r in result.reasons}
    assert deducted[ReasonCode.ROOM_RENT_LIMIT] == Decimal("24000.00")
    assert deducted[ReasonCode.NON_PAYABLE_ITEMS] == Decimal("750.00")
    assert deducted[ReasonCode.COPAY] == Decimal("1245.00")


def test_accident_is_exempt_from_initial_waiting(builder: ClaimBuilder) -> None:
    d = builder.build(Scenario.CLEAN)
    admission = d.documents.claim_form.admission_date
    early = admission - timedelta(days=10)
    policy = d.policy.model_copy(
        update={"inception_date": early, "period_start": early, "period_end": add_months(early, 12)}
    )
    accident = CONDITIONS_BY_KEY["head_injury"]
    form = d.documents.claim_form.model_copy(update={"is_accident": True})
    docs = d.documents.model_copy(update={"claim_form": form})
    assert (
        adjudicate(policy, d.member_id, accident, docs, is_fraud=False).decision != Decision.REJECT
    )
    illness = CONDITIONS_BY_KEY["dengue"]
    form = form.model_copy(update={"is_accident": False})
    docs = d.documents.model_copy(update={"claim_form": form})
    result = adjudicate(policy, d.member_id, illness, docs, is_fraud=False)
    assert result.decision == Decision.REJECT
    assert result.reasons[0].clause_ref == "Excl03"


def test_policy_must_be_in_force(builder: ClaimBuilder) -> None:
    d = builder.build(Scenario.CLEAN)
    policy = d.policy.model_copy(update={"period_end": d.policy.period_start + timedelta(days=1)})
    admission = d.documents.claim_form.admission_date
    if policy.covers(admission):
        pytest.skip("admission happens to fall in the shortened period")
    result = adjudicate(policy, d.member_id, d.condition, d.documents, is_fraud=False)
    assert result.reasons[0].code == ReasonCode.POLICY_NOT_IN_FORCE


def test_add_months_clamps_month_end() -> None:
    assert add_months(date(2025, 1, 31), 1) == date(2025, 2, 28)
    assert add_months(date(2024, 3, 15), -14) == date(2023, 1, 15)
