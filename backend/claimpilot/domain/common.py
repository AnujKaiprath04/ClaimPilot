"""Shared value types used across the claim domain."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum
from typing import Annotated, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

PAISA = Decimal("0.01")


def _quantize_inr(value: Decimal) -> Decimal:
    return value.quantize(PAISA, rounding=ROUND_HALF_UP)


def to_inr(value: Decimal | int | str) -> Decimal:
    """Round any numeric value to whole paise, the smallest unit of INR."""
    return _quantize_inr(Decimal(value))


Money = Annotated[
    Decimal,
    Field(ge=0, max_digits=12, decimal_places=2, description="Amount in INR"),
    AfterValidator(_quantize_inr),
]
"""Non-negative INR amount stored as Decimal with paise precision. Never a float."""


class DomainModel(BaseModel):
    """Base for all domain models: strict about unknown fields, immutable."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class Gender(StrEnum):
    MALE = "male"
    FEMALE = "female"
    OTHER = "other"


class DocumentType(StrEnum):
    CLAIM_FORM = "claim_form"
    HOSPITAL_BILL = "hospital_bill"
    DISCHARGE_SUMMARY = "discharge_summary"


class BoundingBox(DomainModel):
    """Location of a value on a page.

    Coordinates are normalised to [0, 1] with the origin at the top-left corner,
    so they stay valid whatever resolution the page is rendered at in the UI.
    """

    page: int = Field(ge=0, description="Zero-based page index")
    x0: float = Field(ge=0, le=1)
    y0: float = Field(ge=0, le=1)
    x1: float = Field(ge=0, le=1)
    y1: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def _check_ordered(self) -> Self:
        if self.x1 <= self.x0 or self.y1 <= self.y0:
            raise ValueError("bounding box must have x1 > x0 and y1 > y0")
        return self

    def area(self) -> float:
        return (self.x1 - self.x0) * (self.y1 - self.y0)

    def iou(self, other: BoundingBox) -> float:
        """Intersection over union, used to score predicted field locations."""
        if self.page != other.page:
            return 0.0
        ix = max(0.0, min(self.x1, other.x1) - max(self.x0, other.x0))
        iy = max(0.0, min(self.y1, other.y1) - max(self.y0, other.y0))
        inter = ix * iy
        union = self.area() + other.area() - inter
        return inter / union if union > 0 else 0.0
