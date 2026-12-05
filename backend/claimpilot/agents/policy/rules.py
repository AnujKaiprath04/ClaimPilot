"""Deterministic policy rules: eligibility, limits and arithmetic, each with its clause.

An LLM never does arithmetic or date maths here. It only answers the questions
that need reading comprehension (is this diagnosis on the specified-disease
list? is this bill line a non-payable item?), and this module turns those
answers plus the numbers into findings with exact rupee amounts.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal

from claimpilot.agents.policy.models import (
    AssessmentStatus,
    PolicyAssessment,
    PolicyFinding,
    PolicyJudgement,
)
from claimpilot.domain import (
    BillCategory,
    BillLineItem,
    ClaimDocuments,
    Decision,
    Policy,
    ReasonCode,
    to_inr,
)
from claimpilot.rag.wording import Clause

ZERO = Decimal("0")
EXCERPT_CHARS = 280

PROPORTIONATE = frozenset(
    {
        BillCategory.NURSING,
        BillCategory.CONSULTATION,
        BillCategory.PROCEDURE,
        BillCategory.OT_CHARGES,
    }
)
"""Charges reduced in proportion to an over-limit room (C1.iii). Pharmacy,
consumables, implants and investigations are not."""

ClauseLookup = Callable[[str], Clause]


class MemberNotCoveredError(ValueError):
    pass


def waiting_months(clause: Clause) -> int:
    """Months of waiting stated in a specified-disease list clause's title."""
    m = re.search(r"(\d+)-month", clause.title)
    if not m:
        raise ValueError(f"clause {clause.clause_id} states no waiting period")
    return int(m.group(1))


@dataclass
class _Builder:
    clause: ClauseLookup
    findings: list[PolicyFinding]

    def add(
        self,
        code: ReasonCode,
        clause_id: str,
        detail: str,
        amount: Decimal | None = None,
        *,
        source: str = "rule",
    ) -> None:
        c = self.clause(clause_id)
        excerpt = c.text if len(c.text) <= EXCERPT_CHARS else c.text[: EXCERPT_CHARS - 1] + "…"
        self.findings.append(
            PolicyFinding(
                code=code,
                clause_id=c.clause_id,
                clause_title=c.title,
                clause_excerpt=excerpt,
                detail=detail,
                amount_deducted=to_inr(amount) if amount is not None else None,
                source=source,  # type: ignore[arg-type]
            )
        )


def _reject(
    b: _Builder,
    docs: ClaimDocuments,
    code: ReasonCode,
    clause_id: str,
    detail: str,
    *,
    source: str = "rule",
) -> PolicyAssessment:
    b.add(code, clause_id, detail, source=source)
    return PolicyAssessment(
        status=AssessmentStatus.OK,
        decision=Decision.REJECT,
        claimed_amount=docs.claim_form.claimed_amount,
        findings=tuple(b.findings),
    )


def eligibility(
    policy: Policy, member_id: str, docs: ClaimDocuments, clause: ClauseLookup
) -> PolicyAssessment | None:
    """Rejections that need no reading comprehension: policy period, 30-day wait, PED."""
    form = docs.claim_form
    admission = form.admission_date
    try:
        member = policy.member(member_id)
    except KeyError as e:
        raise MemberNotCoveredError(f"member {member_id} is not on policy") from e
    b = _Builder(clause, [])
    if not policy.covers(admission):
        return _reject(
            b,
            docs,
            ReasonCode.POLICY_NOT_IN_FORCE,
            "SCH.1",
            f"Admission on {admission} is outside the policy period "
            f"{policy.period_start} to {policy.period_end}.",
        )
    days = (admission - policy.inception_date).days
    if not form.is_accident and days < policy.terms.initial_waiting_days:
        return _reject(
            b,
            docs,
            ReasonCode.INITIAL_WAITING_PERIOD,
            "Excl03",
            f"Illness admission {days} days after first inception "
            f"({policy.inception_date}); the first "
            f"{policy.terms.initial_waiting_days} days are excluded.",
        )
    months = policy.months_since_inception(admission)
    declared = {code[:3] for code in member.pre_existing_conditions}
    icd = docs.discharge_summary.icd10_code[:3]
    if icd in declared and months < policy.terms.ped_waiting_months:
        return _reject(
            b,
            docs,
            ReasonCode.PRE_EXISTING_DISEASE_WAITING,
            "Excl01",
            f"Diagnosis {docs.discharge_summary.icd10_code} matches declared "
            f"pre-existing disease {icd}; cover has run {months} of the "
            f"{policy.terms.ped_waiting_months} months required.",
        )
    return None


@dataclass
class _Lines:
    admissible: Decimal
    room_deduction: Decimal
    icu_deduction: Decimal
    ratio: Decimal
    non_payable: dict[str, tuple[Decimal, list[str]]]


def _line_amounts(
    items: tuple[BillLineItem, ...],
    judgement: PolicyJudgement,
    room_limit: Decimal,
    icu_limit: Decimal,
) -> _Lines:
    """Allowed amount per bill line: non-payables out, room/ICU caps, C1.iii ratio."""
    non_payable = {n.line_index: n for n in judgement.non_payable_lines}
    room = next(
        (
            li
            for i, li in enumerate(items)
            if li.category is BillCategory.ROOM_RENT and i not in non_payable
        ),
        None,
    )
    ratio = room_limit / room.unit_price if room and room.unit_price > room_limit else Decimal(1)
    out = _Lines(ZERO, ZERO, ZERO, ratio, {})
    for i, li in enumerate(items):
        if i in non_payable:
            total, names = out.non_payable.get(non_payable[i].clause_id, (ZERO, []))
            out.non_payable[non_payable[i].clause_id] = (
                total + li.amount,
                [*names, li.description],
            )
            continue
        if li.category is BillCategory.ROOM_RENT:
            allowed = to_inr(min(li.unit_price, room_limit) * li.quantity)
            out.room_deduction += li.amount - allowed
        elif li.category is BillCategory.ICU:
            allowed = to_inr(min(li.unit_price, icu_limit) * li.quantity)
            out.icu_deduction += li.amount - allowed
        elif li.category in PROPORTIONATE:
            allowed = to_inr(li.amount * ratio)
            out.room_deduction += li.amount - allowed
        else:
            allowed = li.amount
        out.admissible += allowed
    return out


def apply(
    policy: Policy, docs: ClaimDocuments, judgement: PolicyJudgement, clause: ClauseLookup
) -> PolicyAssessment:
    """Specified-disease waiting period, then limits, deductions and co-pay."""
    form, bill = docs.claim_form, docs.hospital_bill
    b = _Builder(clause, [])
    sd = judgement.specified_disease
    if sd.listed and sd.clause_id and not form.is_accident:
        months = policy.months_since_inception(form.admission_date)
        required = waiting_months(clause(sd.clause_id))
        if months < required:
            return _reject(
                b,
                docs,
                ReasonCode.SPECIFIC_DISEASE_WAITING,
                sd.clause_id,
                f"{docs.discharge_summary.primary_diagnosis} is on the "
                f"{required}-month specified-disease list; cover has run "
                f"{months} months. {sd.rationale}",
                source="llm",
            )

    terms, si = policy.terms, policy.sum_insured
    room_limit, icu_limit = terms.room_rent_limit(si), terms.icu_limit(si)
    lines = _line_amounts(bill.line_items, judgement, room_limit, icu_limit)
    admissible, room_ded, icu_ded, ratio = (
        lines.admissible,
        lines.room_deduction,
        lines.icu_deduction,
        lines.ratio,
    )
    np_by_clause = lines.non_payable

    for clause_id, (amount, names) in sorted(np_by_clause.items()):
        b.add(
            ReasonCode.NON_PAYABLE_ITEMS,
            clause_id,
            f"Not payable: {', '.join(names)}.",
            amount,
            source="llm",
        )
    if room_ded:
        detail = f"Room rent above Rs {room_limit:.0f}/day (2% of sum insured, max Rs 5,000)"
        if ratio < 1:
            detail += f"; other charges paid at {ratio:.1%} (C1.iii)"
        b.add(ReasonCode.ROOM_RENT_LIMIT, "C1.i", detail + ".", room_ded)
    if icu_ded:
        b.add(
            ReasonCode.ICU_LIMIT,
            "C1.ii",
            f"ICU charges above Rs {icu_limit:.0f}/day are not payable.",
            icu_ded,
        )
    if judgement.is_cataract_treatment and admissible > (cap := terms.cataract_limit(si)):
        b.add(
            ReasonCode.CATARACT_LIMIT,
            "C3",
            f"Cataract treatment is capped at Rs {cap:.0f} per eye.",
            admissible - cap,
            source="llm",
        )
        admissible = cap

    copay = to_inr(admissible * terms.copay_pct)
    payable = admissible - copay
    b.add(
        ReasonCode.COPAY,
        "G4",
        f"{terms.copay_pct * 100:.0f}% co-payment on the admissible Rs {admissible:.2f}.",
        copay,
    )
    if payable > si:
        b.add(
            ReasonCode.SUM_INSURED_LIMIT,
            "C1",
            "Payable amount capped at the sum insured.",
            payable - si,
        )
        payable = si

    beyond_copay = any(f.code is not ReasonCode.COPAY for f in b.findings)
    return PolicyAssessment(
        status=AssessmentStatus.OK,
        decision=Decision.PARTIAL if beyond_copay else Decision.APPROVE,
        claimed_amount=form.claimed_amount,
        admissible_amount=to_inr(admissible),
        payable_amount=to_inr(payable),
        findings=tuple(b.findings),
    )
