"""Fraud features: what an investigator looks at, as numbers.

Each feature compares the claim with what is normal: unit prices against the
usual price of the same item, length of stay and bill size against claims for
the same diagnosis, how soon after the policy started the admission happened,
and how closely the bill matches an earlier one. "Normal" (`ReferenceStats`)
is fitted on legitimate historical claims; no personal data is used.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from statistics import median

from claimpilot.domain import BillCategory, ClaimDocuments, Policy
from claimpilot.fraud.similarity import SimilarClaim

CLINICAL = frozenset(
    {
        BillCategory.ROOM_RENT,
        BillCategory.ICU,
        BillCategory.NURSING,
        BillCategory.CONSULTATION,
        BillCategory.PROCEDURE,
        BillCategory.OT_CHARGES,
        BillCategory.INVESTIGATIONS,
    }
)

FEATURES: tuple[str, ...] = (
    "days_since_inception",
    "is_accident",
    "los_nights",
    "los_vs_typical",
    "bill_vs_typical",
    "unit_price_ratio_median",
    "unit_price_ratio_max",
    "claimed_vs_sum_insured",
    "room_rent_vs_limit",
    "line_items",
    "submission_delay_days",
    "patient_age",
    "dup_similarity",
    "dup_line_overlap",
    "dup_bill_number_match",
)


def _p90(values: list[float]) -> float:
    s = sorted(values)
    return s[min(len(s) - 1, int(0.9 * len(s)))]


@dataclass
class ReferenceStats:
    """Typical values from legitimate claims: per item price, per diagnosis stay and bill."""

    item_price: dict[str, float] = field(default_factory=dict)
    los_p90: dict[str, float] = field(default_factory=dict)
    bill_median: dict[str, float] = field(default_factory=dict)
    global_los_p90: float = 5.0
    global_bill_median: float = 50_000.0

    @classmethod
    def fit(cls, claims: Iterable[ClaimDocuments]) -> ReferenceStats:
        prices: dict[str, list[float]] = defaultdict(list)
        los: dict[str, list[float]] = defaultdict(list)
        bills: dict[str, list[float]] = defaultdict(list)
        for docs in claims:
            icd = docs.discharge_summary.icd10_code[:3]
            los[icd].append(float(docs.discharge_summary.length_of_stay))
            bills[icd].append(float(docs.hospital_bill.gross_amount))
            for li in docs.hospital_bill.line_items:
                if li.category in CLINICAL:
                    prices[_item_key(li.description)].append(float(li.unit_price))
        all_los = [v for vs in los.values() for v in vs]
        all_bills = [v for vs in bills.values() for v in vs]
        return cls(
            item_price={k: median(v) for k, v in prices.items() if len(v) >= 3},
            los_p90={k: max(_p90(v), 1.0) for k, v in los.items() if len(v) >= 5},
            bill_median={k: median(v) for k, v in bills.items() if len(v) >= 5},
            global_los_p90=max(_p90(all_los), 1.0) if all_los else 5.0,
            global_bill_median=median(all_bills) if all_bills else 50_000.0,
        )

    def save(self, path: Path) -> None:
        path.write_text(json.dumps(asdict(self), indent=1, sort_keys=True))

    @classmethod
    def load(cls, path: Path) -> ReferenceStats:
        return cls(**json.loads(path.read_text()))


def _item_key(description: str) -> str:
    # "Surgeon fee - <procedure>" varies by procedure; keep the procedure in the key.
    return " ".join(description.casefold().split())


@dataclass(frozen=True, slots=True)
class FeatureRow:
    values: dict[str, float]
    typical_los: float
    typical_bill: float

    def vector(self) -> list[float]:
        return [self.values[f] for f in FEATURES]


def compute(
    docs: ClaimDocuments,
    policy: Policy,
    member_id: str,
    ref: ReferenceStats,
    similar: list[SimilarClaim],
) -> FeatureRow:
    form, bill, ds = docs.claim_form, docs.hospital_bill, docs.discharge_summary
    icd = ds.icd10_code[:3]
    typical_los = ref.los_p90.get(icd, ref.global_los_p90)
    typical_bill = ref.bill_median.get(icd, ref.global_bill_median)
    ratios = [
        float(li.unit_price) / ref.item_price[key]
        for li in bill.line_items
        if li.category in CLINICAL
        and (key := _item_key(li.description)) in ref.item_price
        and ref.item_price[key] > 0
    ]
    room = next((li for li in bill.line_items if li.category is BillCategory.ROOM_RENT), None)
    limit = policy.terms.room_rent_limit(policy.sum_insured)
    try:
        dob = policy.member(member_id).date_of_birth
        age = (form.admission_date - dob).days / 365.25
    except KeyError:
        age = float(ds.patient_age)
    top = similar[0] if similar else None
    values = {
        "days_since_inception": float((form.admission_date - policy.inception_date).days),
        "is_accident": float(form.is_accident),
        "los_nights": float(ds.length_of_stay),
        "los_vs_typical": ds.length_of_stay / typical_los,
        "bill_vs_typical": float(bill.gross_amount) / typical_bill,
        "unit_price_ratio_median": median(ratios) if ratios else 1.0,
        "unit_price_ratio_max": max(ratios) if ratios else 1.0,
        "claimed_vs_sum_insured": float(form.claimed_amount / policy.sum_insured),
        "room_rent_vs_limit": float(room.unit_price / limit) if room and limit else 0.0,
        "line_items": float(len(bill.line_items)),
        "submission_delay_days": float((form.submitted_on - form.discharge_date).days),
        "patient_age": round(age, 1),
        "dup_similarity": top.similarity if top else 0.0,
        "dup_line_overlap": top.line_overlap if top else 0.0,
        "dup_bill_number_match": {"exact": 2.0, "near": 1.0}.get(top.bill_number_match, 0.0)
        if top
        else 0.0,
    }
    return FeatureRow(values, typical_los, typical_bill)


def explain(feature: str, row: FeatureRow) -> str:
    """One plain-language sentence for a feature's value on this claim."""
    v = row.values
    texts = {
        "days_since_inception": f"Admitted {v['days_since_inception']:.0f} days after the "
        "policy started",
        "is_accident": "Admission was due to an accident"
        if v["is_accident"]
        else "Admission was for an illness, not an accident",
        "los_nights": f"Stayed {v['los_nights']:.0f} night(s)",
        "los_vs_typical": f"Stay of {v['los_nights']:.0f} night(s) against a usual maximum of "
        f"{row.typical_los:.0f} for this diagnosis",
        "bill_vs_typical": f"Bill is {v['bill_vs_typical']:.1f}x the typical amount for this "
        "diagnosis",
        "unit_price_ratio_median": f"Item prices are {v['unit_price_ratio_median']:.1f}x the "
        "usual rate (median across clinical items)",
        "unit_price_ratio_max": f"Most over-priced item is {v['unit_price_ratio_max']:.1f}x its "
        "usual rate",
        "claimed_vs_sum_insured": f"Claim is {v['claimed_vs_sum_insured']:.0%} of the sum insured",
        "room_rent_vs_limit": f"Room rent is {v['room_rent_vs_limit']:.1f}x the policy's daily "
        "limit",
        "line_items": f"Bill has {v['line_items']:.0f} line items",
        "submission_delay_days": f"Submitted {v['submission_delay_days']:.0f} days after discharge",
        "patient_age": f"Patient aged {v['patient_age']:.0f}",
        "dup_similarity": f"Closest earlier bill scores {v['dup_similarity']:.2f} on similarity",
        "dup_line_overlap": f"{v['dup_line_overlap']:.0%} of bill lines match an earlier claim",
        "dup_bill_number_match": {
            2.0: "Bill number is identical to an earlier claim's",
            1.0: "Bill number is within 10 of an earlier claim's",
        }.get(v["dup_bill_number_match"], "Bill number matches no earlier claim"),
    }
    return texts[feature]
