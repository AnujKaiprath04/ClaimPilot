import pytest

from claimgen.scenarios import FRAUD_SCENARIOS, Scenario, scenario_counts


@pytest.mark.parametrize("n", [12, 100, 300, 1001])
def test_counts_sum_to_n(n: int) -> None:
    assert sum(scenario_counts(n).values()) == n


def test_default_mix_for_300_claims_is_15_percent_fraud() -> None:
    counts = scenario_counts(300)
    assert sum(counts[s] for s in FRAUD_SCENARIOS) == 45
    assert counts[Scenario.CLEAN] == 120


def test_fraud_rate_override() -> None:
    counts = scenario_counts(200, fraud_rate=0.25)
    assert sum(counts[s] for s in FRAUD_SCENARIOS) == 50
    assert sum(counts.values()) == 200
    with pytest.raises(ValueError, match="fraud_rate"):
        scenario_counts(10, fraud_rate=1.5)
