"""Scenario mix for the synthetic dataset.

Each claim is generated *for* a scenario, so the dataset has a controlled mix
of clean approvals, partial payments, rule-based rejections and fraud. The
ground-truth decision is still computed independently by the adjudicator.
"""

from __future__ import annotations

from enum import StrEnum

from claimpilot.domain import FraudPattern


class Scenario(StrEnum):
    CLEAN = "clean"
    ROOM_RENT_EXCESS = "room_rent_excess"
    NON_PAYABLES = "non_payables"
    CATARACT_SUBLIMIT = "cataract_sublimit"
    ICU_EXCESS = "icu_excess"
    INITIAL_WAITING = "initial_waiting"
    SPECIFIC_WAITING = "specific_waiting"
    PED_WAITING = "ped_waiting"
    FRAUD_INFLATED = "fraud_inflated_bill"
    FRAUD_EARLY_POLICY = "fraud_early_policy"
    FRAUD_DUPLICATE = "fraud_duplicate_bill"
    FRAUD_UNUSUAL_LOS = "fraud_unusual_los"


SCENARIO_WEIGHTS: dict[Scenario, float] = {
    Scenario.CLEAN: 0.40,
    Scenario.ROOM_RENT_EXCESS: 0.12,
    Scenario.NON_PAYABLES: 0.12,
    Scenario.CATARACT_SUBLIMIT: 0.04,
    Scenario.ICU_EXCESS: 0.03,
    Scenario.INITIAL_WAITING: 0.04,
    Scenario.SPECIFIC_WAITING: 0.04,
    Scenario.PED_WAITING: 0.06,
    Scenario.FRAUD_INFLATED: 0.04,
    Scenario.FRAUD_EARLY_POLICY: 0.04,
    Scenario.FRAUD_DUPLICATE: 0.035,
    Scenario.FRAUD_UNUSUAL_LOS: 0.035,
}

FRAUD_SCENARIOS: dict[Scenario, FraudPattern] = {
    Scenario.FRAUD_INFLATED: FraudPattern.INFLATED_BILL,
    Scenario.FRAUD_EARLY_POLICY: FraudPattern.EARLY_POLICY_CLAIM,
    Scenario.FRAUD_DUPLICATE: FraudPattern.DUPLICATE_BILL,
    Scenario.FRAUD_UNUSUAL_LOS: FraudPattern.UNUSUAL_LENGTH_OF_STAY,
}


def scenario_counts(n: int, fraud_rate: float | None = None) -> dict[Scenario, int]:
    """Split n claims across scenarios (largest-remainder rounding, exact total).

    `fraud_rate` rescales the fraud scenarios to that share of the dataset.
    """
    weights = dict(SCENARIO_WEIGHTS)
    if fraud_rate is not None:
        if not 0 <= fraud_rate < 1:
            raise ValueError("fraud_rate must be in [0, 1)")
        fraud_total = sum(weights[s] for s in FRAUD_SCENARIOS)
        legit_total = 1 - fraud_total
        weights = {
            s: w / fraud_total * fraud_rate
            if s in FRAUD_SCENARIOS
            else w / legit_total * (1 - fraud_rate)
            for s, w in weights.items()
        }

    raw = {s: w * n for s, w in weights.items()}
    counts = {s: int(v) for s, v in raw.items()}
    remainder = n - sum(counts.values())
    by_fraction = sorted(raw, key=lambda s: (raw[s] - counts[s], -list(raw).index(s)), reverse=True)
    for s in by_fraction[:remainder]:
        counts[s] += 1
    return counts
