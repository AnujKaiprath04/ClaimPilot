from __future__ import annotations

from collections import Counter

from claimgen.dataset import GenerationConfig, build_drafts
from claimgen.scenarios import Scenario
from claimpilot.domain import FraudPattern


def _fingerprint(cfg: GenerationConfig) -> list[str]:
    return [d.documents.model_dump_json() + d.policy.model_dump_json() for d in build_drafts(cfg)]


def test_same_seed_same_claims() -> None:
    cfg = GenerationConfig(n=40, seed=7, render=False)
    assert _fingerprint(cfg) == _fingerprint(cfg)


def test_different_seed_different_claims() -> None:
    a = _fingerprint(GenerationConfig(n=40, seed=7, render=False))
    b = _fingerprint(GenerationConfig(n=40, seed=8, render=False))
    assert a != b


def test_full_300_claim_mix() -> None:
    drafts = build_drafts(GenerationConfig(n=300, seed=42, render=False))
    assert len(drafts) == 300
    patterns = Counter(p for d in drafts for p in d.fraud_patterns)
    assert sum(patterns.values()) == 45
    assert set(patterns) == set(FraudPattern)
    submitted = [d.documents.claim_form.submitted_on for d in drafts]
    assert submitted == sorted(submitted), "claims are ordered by submission date"


def test_duplicates_reuse_an_earlier_bill_for_a_different_person() -> None:
    drafts = build_drafts(GenerationConfig(n=300, seed=42, render=False))
    dups = [d for d in drafts if d.scenario == Scenario.FRAUD_DUPLICATE]
    assert dups
    for dup in dups:
        src = dup.duplicate_source
        assert src is not None
        assert dup.documents.hospital_bill.line_items == src.documents.hospital_bill.line_items
        assert dup.documents.hospital_bill.patient_name != src.documents.hospital_bill.patient_name
        assert dup.documents.claim_form.submitted_on > src.documents.claim_form.submitted_on


def test_unusual_los_is_far_beyond_typical() -> None:
    drafts = build_drafts(GenerationConfig(n=300, seed=42, render=False))
    for d in drafts:
        los = d.documents.discharge_summary.length_of_stay
        if d.scenario == Scenario.FRAUD_UNUSUAL_LOS:
            assert los >= d.condition.los[1] + 5
        elif not d.is_fraud:
            assert d.condition.los[0] <= los <= d.condition.los[1]


def test_inflated_bills_cost_more_than_clean_ones_for_same_condition() -> None:
    drafts = build_drafts(GenerationConfig(n=300, seed=42, render=False))
    by_cond: dict[str, dict[bool, list[float]]] = {}
    for d in drafts:
        if d.scenario in (Scenario.CLEAN, Scenario.FRAUD_INFLATED):
            per_day = float(d.documents.hospital_bill.gross_amount) / max(
                d.documents.discharge_summary.length_of_stay, 1
            )
            by_cond.setdefault(d.condition.key, {}).setdefault(d.is_fraud, []).append(per_day)
    compared = 0
    for groups in by_cond.values():
        if True in groups and False in groups:
            assert max(groups[True]) > min(groups[False])
            compared += 1
    assert compared > 0
