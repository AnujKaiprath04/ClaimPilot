"""Deterministic rules engine that produces the ground-truth decision.

This is the answer key for evaluation, not the production decision agent: it
sees the true document contents and the fraud flag, which the agents never do.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from claimgen.catalog import CLAUSES, NON_PAYABLE_NAMES, Condition
from claimpilot.domain import (
    BillCategory,
    BillLineItem,
    ClaimDocuments,
    Decision,
    DecisionReason,
    Policy,
    ReasonCode,
    to_inr,
)

ZERO = Decimal("0")

# Room-rent overage is applied proportionately to these categories only.
# IRDAI rules exclude pharmacy, consumables, implants and diagnostics.
PROPORTIONATE_CATEGORIES = frozenset(
    {
        BillCategory.NURSING,
        BillCategory.CONSULTATION,
        BillCategory.PROCEDURE,
        BillCategory.OT_CHARGES,
    }
)


@dataclass(frozen=True, slots=True)
class Adjudication:
    decision: Decision
    payable: Decimal
    reasons: tuple[DecisionReason, ...]


def _reject(code: ReasonCode, clause_key: str, detail: str) -> Adjudication:
    reason = DecisionReason(code=code, clause_ref=CLAUSES[clause_key], detail=detail)
    return Adjudication(Decision.REJECT, ZERO, (reason,))


def _eligibility(
    policy: Policy, member_id: str, condition: Condition, admission: date, is_accident: bool
) -> Adjudication | None:
    """Return a rejection if the claim is not admissible at all, else None."""
    if not policy.covers(admission):
        return _reject(
            ReasonCode.POLICY_NOT_IN_FORCE,
            "not_in_force",
            "Admission date is outside the policy period.",
        )
    days_covered = (admission - policy.inception_date).days
    if not is_accident and days_covered < policy.terms.initial_waiting_days:
        return _reject(
            ReasonCode.INITIAL_WAITING_PERIOD,
            "initial_waiting",
            f"Illness admission {days_covered} days after inception; "
            f"{policy.terms.initial_waiting_days}-day initial waiting period applies.",
        )
    months = policy.months_since_inception(admission)
    if not is_accident and condition.waiting_months and months < condition.waiting_months:
        return _reject(
            ReasonCode.SPECIFIC_DISEASE_WAITING,
            "specific_waiting",
            f"{condition.diagnosis} has a {condition.waiting_months}-month waiting period; "
            f"cover has run {months} months.",
        )
    member = policy.member(member_id)
    declared = {code[:3] for code in member.pre_existing_conditions}
    if condition.icd_category in declared and months < policy.terms.ped_waiting_months:
        return _reject(
            ReasonCode.PRE_EXISTING_DISEASE_WAITING,
            "ped",
            f"Declared pre-existing condition ({condition.icd10}); "
            f"{policy.terms.ped_waiting_months}-month waiting period; "
            f"cover has run {months} months.",
        )
    return None


def _reason(code: ReasonCode, clause_key: str, detail: str, amount: Decimal) -> DecisionReason:
    return DecisionReason(
        code=code, clause_ref=CLAUSES[clause_key], detail=detail, amount_deducted=to_inr(amount)
    )


@dataclass(frozen=True, slots=True)
class _LineResult:
    admissible: Decimal
    room_deduction: Decimal
    icu_deduction: Decimal
    non_payable: Decimal


def _apply_line_limits(
    lines: tuple[BillLineItem, ...], room_limit: Decimal, icu_limit: Decimal
) -> _LineResult:
    """Apply non-payables, room/ICU caps and proportionate deduction line by line."""
    room = next((li for li in lines if li.category == BillCategory.ROOM_RENT), None)
    ratio = room_limit / room.unit_price if room and room.unit_price > room_limit else Decimal(1)
    admissible = room_ded = icu_ded = non_payable = ZERO
    for li in lines:
        if li.description in NON_PAYABLE_NAMES:
            non_payable += li.amount
            continue
        if li.category == BillCategory.ROOM_RENT:
            allowed = to_inr(min(li.unit_price, room_limit) * li.quantity)
            room_ded += li.amount - allowed
        elif li.category == BillCategory.ICU:
            allowed = to_inr(min(li.unit_price, icu_limit) * li.quantity)
            icu_ded += li.amount - allowed
        elif li.category in PROPORTIONATE_CATEGORIES:
            allowed = to_inr(li.amount * ratio)
            room_ded += li.amount - allowed
        else:
            allowed = li.amount
        admissible += allowed
    return _LineResult(admissible, room_ded, icu_ded, non_payable)


def adjudicate(
    policy: Policy,
    member_id: str,
    condition: Condition,
    documents: ClaimDocuments,
    *,
    is_fraud: bool,
) -> Adjudication:
    if is_fraud:
        return _reject(
            ReasonCode.FRAUD_SUSPECTED,
            "fraud",
            "Claim shows fraud indicators and is not payable as submitted.",
        )
    form = documents.claim_form
    rejected = _eligibility(policy, member_id, condition, form.admission_date, form.is_accident)
    if rejected:
        return rejected

    terms, si = policy.terms, policy.sum_insured
    room_limit, icu_limit = terms.room_rent_limit(si), terms.icu_limit(si)
    res = _apply_line_limits(documents.hospital_bill.line_items, room_limit, icu_limit)
    admissible = res.admissible
    reasons: list[DecisionReason] = []
    if res.non_payable:
        reasons.append(
            _reason(
                ReasonCode.NON_PAYABLE_ITEMS,
                "non_payable",
                "Non-medical items are not payable.",
                res.non_payable,
            )
        )
    if res.room_deduction:
        reasons.append(
            _reason(
                ReasonCode.ROOM_RENT_LIMIT,
                "room_rent",
                f"Room rent above Rs {room_limit:.0f}/day; proportionate deduction applied.",
                res.room_deduction,
            )
        )
    if res.icu_deduction:
        reasons.append(
            _reason(
                ReasonCode.ICU_LIMIT,
                "icu",
                f"ICU charges above Rs {icu_limit:.0f}/day.",
                res.icu_deduction,
            )
        )
    if condition.is_cataract and admissible > (cap := terms.cataract_limit(si)):
        reasons.append(
            _reason(
                ReasonCode.CATARACT_LIMIT,
                "cataract",
                f"Cataract limited to Rs {cap:.0f} per eye.",
                admissible - cap,
            )
        )
        admissible = cap

    copay = to_inr(admissible * terms.copay_pct)
    payable = admissible - copay
    reasons.append(
        _reason(
            ReasonCode.COPAY,
            "copay",
            f"{terms.copay_pct * 100:.0f}% co-payment on admissible amount.",
            copay,
        )
    )
    if payable > si:
        reasons.append(
            _reason(
                ReasonCode.SUM_INSURED_LIMIT,
                "sum_insured",
                "Payable amount capped at the sum insured.",
                payable - si,
            )
        )
        payable = si

    beyond_copay = any(r.code != ReasonCode.COPAY for r in reasons)
    decision = Decision.PARTIAL if beyond_copay else Decision.APPROVE
    return Adjudication(decision, to_inr(payable), tuple(reasons))
