"""Rule flags: simple, explainable red flags that stand next to the model score.

They are not the decision. They tell the reviewer *why* to look, and they are a
baseline the model must beat (the eval reports both).
"""

from __future__ import annotations

from dataclasses import dataclass

from claimpilot.domain import FraudPattern
from claimpilot.fraud.features import FeatureRow

EARLY_DAYS = 90
LONG_STAY = 1.5
PRICE_OUTLIER = 1.8
DUPLICATE_OVERLAP = 0.8


@dataclass(frozen=True, slots=True)
class RuleFlag:
    pattern: FraudPattern
    clause_id: str
    detail: str


def flags(row: FeatureRow, duplicate_of: str | None = None) -> list[RuleFlag]:
    v = row.values
    out = []
    if not v["is_accident"] and v["days_since_inception"] < EARLY_DAYS:
        out.append(
            RuleFlag(
                FraudPattern.EARLY_POLICY_CLAIM,
                "G2",
                f"Illness admission {v['days_since_inception']:.0f} days after the "
                f"policy started (under {EARLY_DAYS}).",
            )
        )
    if v["los_vs_typical"] > LONG_STAY:
        out.append(
            RuleFlag(
                FraudPattern.UNUSUAL_LENGTH_OF_STAY,
                "G8",
                f"{v['los_nights']:.0f}-night stay is {v['los_vs_typical']:.1f}x "
                f"the usual maximum ({row.typical_los:.0f}) for this diagnosis.",
            )
        )
    if v["unit_price_ratio_median"] > PRICE_OUTLIER:
        out.append(
            RuleFlag(
                FraudPattern.INFLATED_BILL,
                "G8",
                f"Clinical items are billed at {v['unit_price_ratio_median']:.1f}x "
                "their usual rates.",
            )
        )
    if v["dup_line_overlap"] >= DUPLICATE_OVERLAP and duplicate_of:
        out.append(
            RuleFlag(
                FraudPattern.DUPLICATE_BILL,
                "G2",
                f"{v['dup_line_overlap']:.0%} of bill lines match earlier claim "
                f"{duplicate_of} for a different insured person.",
            )
        )
    return out
