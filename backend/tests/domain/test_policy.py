from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from claimpilot.domain import Gender, InsuredMember, Policy, PolicyTerms


def _member() -> InsuredMember:
    return InsuredMember(
        member_id="M1-01",
        name="Test Person",
        gender=Gender.FEMALE,
        date_of_birth=date(1980, 1, 1),
        relationship="self",
    )


def _policy(**overrides: object) -> Policy:
    fields: dict[str, object] = {
        "policy_number": "AS/TST/2024/00000001",
        "insurer_name": "Test Insurer",
        "holder_name": "Test Person",
        "phone": "+91 9000000000",
        "sum_insured": Decimal("300000"),
        "inception_date": date(2023, 3, 15),
        "period_start": date(2025, 3, 15),
        "period_end": date(2026, 3, 14),
        "members": (_member(),),
    }
    fields.update(overrides)
    return Policy.model_validate(fields)


@pytest.mark.parametrize("si", ["40000", "1050000", "275000"])
def test_sum_insured_must_be_50k_steps_within_range(si: str) -> None:
    with pytest.raises(ValidationError):
        _policy(sum_insured=Decimal(si))


@pytest.mark.parametrize(
    ("si", "room", "icu", "cataract"),
    [
        ("100000", "2000", "5000", "25000"),
        ("200000", "4000", "10000", "40000"),
        ("500000", "5000", "10000", "40000"),
    ],
)
def test_arogya_sanjeevani_limits(si: str, room: str, icu: str, cataract: str) -> None:
    terms = PolicyTerms()
    assert terms.room_rent_limit(Decimal(si)) == Decimal(room)
    assert terms.icu_limit(Decimal(si)) == Decimal(icu)
    assert terms.cataract_limit(Decimal(si)) == Decimal(cataract)


def test_months_since_inception_counts_whole_months() -> None:
    p = _policy()
    assert p.months_since_inception(date(2023, 4, 14)) == 0
    assert p.months_since_inception(date(2023, 4, 15)) == 1
    assert p.months_since_inception(date(2026, 3, 15)) == 36
    assert p.months_since_inception(date(2020, 1, 1)) == 0


def test_period_and_inception_order_validated() -> None:
    with pytest.raises(ValidationError):
        _policy(period_end=date(2025, 3, 1))
    with pytest.raises(ValidationError):
        _policy(inception_date=date(2025, 4, 1))


def test_member_lookup() -> None:
    p = _policy()
    assert p.member("M1-01").name == "Test Person"
    with pytest.raises(KeyError):
        p.member("nope")
