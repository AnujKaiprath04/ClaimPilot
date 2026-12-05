"""Policy model, based on the IRDAI standard Arogya Sanjeevani product.

The default `PolicyTerms` values mirror the standard product wording (room rent
2% of sum insured up to Rs 5,000/day, ICU 5% up to Rs 10,000/day, 5% co-pay,
30-day initial waiting, 24/36-month specific waiting, 36-month pre-existing
disease waiting, cataract 25% of SI or Rs 40,000 per eye). Clause references
point at the policy wording ingested in Phase 3.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Self

from pydantic import Field, field_validator, model_validator

from claimpilot.domain.common import DomainModel, Gender, Money

SUM_INSURED_STEP = Decimal("50000")
SUM_INSURED_MIN = Decimal("50000")
SUM_INSURED_MAX = Decimal("1000000")


class PolicyTerms(DomainModel):
    """Financial limits and waiting periods of the product."""

    product_code: str = "AROGYA_SANJEEVANI"
    product_name: str = "Arogya Sanjeevani Policy"
    room_rent_pct: Decimal = Decimal("0.02")
    room_rent_cap: Money = Decimal("5000")
    icu_pct: Decimal = Decimal("0.05")
    icu_cap: Money = Decimal("10000")
    copay_pct: Decimal = Decimal("0.05")
    initial_waiting_days: int = 30
    specific_waiting_months: int = 24
    specific_waiting_long_months: int = 36
    ped_waiting_months: int = 36
    cataract_pct: Decimal = Decimal("0.25")
    cataract_cap_per_eye: Money = Decimal("40000")
    claim_submission_days: int = 30

    def room_rent_limit(self, sum_insured: Decimal) -> Decimal:
        return min(sum_insured * self.room_rent_pct, self.room_rent_cap)

    def icu_limit(self, sum_insured: Decimal) -> Decimal:
        return min(sum_insured * self.icu_pct, self.icu_cap)

    def cataract_limit(self, sum_insured: Decimal) -> Decimal:
        return min(sum_insured * self.cataract_pct, self.cataract_cap_per_eye)


class InsuredMember(DomainModel):
    member_id: str = Field(min_length=3)
    name: str = Field(min_length=2)
    gender: Gender
    date_of_birth: date
    relationship: str = Field(description="self, spouse, son, daughter, father, mother")
    pre_existing_conditions: tuple[str, ...] = Field(
        default=(), description="ICD-10 codes declared at inception"
    )


class Policy(DomainModel):
    policy_number: str = Field(min_length=6)
    insurer_name: str
    holder_name: str
    phone: str
    sum_insured: Money
    inception_date: date = Field(description="First ever start date; drives waiting periods")
    period_start: date = Field(description="Start of the current policy year")
    period_end: date
    members: tuple[InsuredMember, ...] = Field(min_length=1)
    terms: PolicyTerms = PolicyTerms()

    @field_validator("sum_insured")
    @classmethod
    def _sum_insured_in_steps(cls, v: Decimal) -> Decimal:
        if not SUM_INSURED_MIN <= v <= SUM_INSURED_MAX or v % SUM_INSURED_STEP != 0:
            raise ValueError("sum insured must be Rs 50,000 to Rs 10,00,000 in steps of 50,000")
        return v

    @model_validator(mode="after")
    def _check_dates(self) -> Self:
        if self.period_end <= self.period_start:
            raise ValueError("period_end must be after period_start")
        if self.inception_date > self.period_start:
            raise ValueError("inception_date cannot be after period_start")
        return self

    def member(self, member_id: str) -> InsuredMember:
        for m in self.members:
            if m.member_id == member_id:
                return m
        raise KeyError(member_id)

    def months_since_inception(self, on: date) -> int:
        """Whole months of continuous cover on a given date."""
        months = (on.year - self.inception_date.year) * 12 + on.month - self.inception_date.month
        if on.day < self.inception_date.day:
            months -= 1
        return max(months, 0)

    def covers(self, on: date) -> bool:
        return self.period_start <= on <= self.period_end
