"""Find earlier claims whose hospital bill looks like this one.

Duplicate-bill fraud re-submits a real bill under another person, sometimes
with the bill number nudged. A bill is fingerprinted as the multiset of its
(description, amount) lines; two bills are compared by weighted Jaccard
overlap plus hospital, admission date and bill-number closeness. The same
search powers the "similar claims" panel in the reviewer workbench.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from typing import Protocol

from claimpilot.domain import HospitalBill

LINE_WEIGHT = 0.6
HOSPITAL_WEIGHT = 0.1
ADMISSION_WEIGHT = 0.15
BILL_NUMBER_WEIGHT = 0.15
NEAR_BILL_NUMBER = 10


@dataclass(frozen=True, slots=True)
class BillRecord:
    claim_id: str
    member_id: str
    hospital_id: str
    bill_number: str
    admission_date: date
    gross_amount: str
    lines: Counter[tuple[str, str]]

    @classmethod
    def of(cls, claim_id: str, member_id: str, bill: HospitalBill) -> BillRecord:
        lines = Counter((li.description.casefold(), f"{li.amount:.2f}") for li in bill.line_items)
        return cls(
            claim_id,
            member_id,
            bill.hospital.hospital_id,
            bill.bill_number,
            bill.admission_date,
            f"{bill.gross_amount:.2f}",
            lines,
        )


@dataclass(frozen=True, slots=True)
class SimilarClaim:
    claim_id: str
    similarity: float
    line_overlap: float
    same_hospital: bool
    same_admission_date: bool
    bill_number_match: str
    """'exact', 'near' (same prefix, number within 10), or 'no'."""
    different_member: bool

    def describe(self) -> str:
        parts = [f"{self.line_overlap:.0%} of bill lines identical"]
        if self.same_admission_date:
            parts.append("same admission date")
        if self.bill_number_match != "no":
            parts.append(f"{self.bill_number_match} bill number match")
        if self.different_member:
            parts.append("different insured person")
        return f"{self.claim_id}: " + ", ".join(parts)


def _bill_number_match(a: str, b: str) -> str:
    if a == b:
        return "exact"
    ma, mb = re.match(r"(.*?)(\d+)$", a), re.match(r"(.*?)(\d+)$", b)
    if (
        ma
        and mb
        and ma.group(1) == mb.group(1)
        and abs(int(ma.group(2)) - int(mb.group(2))) <= NEAR_BILL_NUMBER
    ):
        return "near"
    return "no"


def compare(new: BillRecord, old: BillRecord) -> SimilarClaim:
    union = sum((new.lines | old.lines).values())
    overlap = sum((new.lines & old.lines).values()) / union if union else 0.0
    same_hospital = new.hospital_id == old.hospital_id
    same_adm = new.admission_date == old.admission_date
    number = _bill_number_match(new.bill_number, old.bill_number) if same_hospital else "no"
    score = (
        LINE_WEIGHT * overlap
        + HOSPITAL_WEIGHT * same_hospital
        + ADMISSION_WEIGHT * same_adm
        + BILL_NUMBER_WEIGHT * (number != "no")
    )
    return SimilarClaim(
        old.claim_id,
        round(score, 4),
        round(overlap, 4),
        same_hospital,
        same_adm,
        number,
        new.member_id != old.member_id,
    )


class ClaimHistory(Protocol):
    def similar(self, record: BillRecord, k: int = 3) -> list[SimilarClaim]: ...

    def add(self, record: BillRecord) -> None: ...


@dataclass
class InMemoryClaimHistory:
    """Earlier claims, indexed by hospital (a duplicate bill names the same hospital)."""

    by_hospital: dict[str, list[BillRecord]] = field(default_factory=dict)

    def add(self, record: BillRecord) -> None:
        self.by_hospital.setdefault(record.hospital_id, []).append(record)

    def similar(self, record: BillRecord, k: int = 3) -> list[SimilarClaim]:
        found = [
            compare(record, old)
            for old in self.by_hospital.get(record.hospital_id, [])
            if old.claim_id != record.claim_id
        ]
        return sorted(found, key=lambda s: -s.similarity)[:k]
