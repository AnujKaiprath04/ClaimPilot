from decimal import Decimal

import pytest
from pydantic import BaseModel, ValidationError

from claimpilot.domain import BoundingBox, Money, to_inr


class _Priced(BaseModel):
    amount: Money


def test_money_is_decimal_with_paise_precision() -> None:
    assert _Priced(amount=Decimal("1500.5")).amount == Decimal("1500.50")
    assert _Priced(amount=Decimal("10")).amount.as_tuple().exponent == -2


def test_money_rejects_negative_and_sub_paise() -> None:
    with pytest.raises(ValidationError):
        _Priced(amount=Decimal("-1"))
    with pytest.raises(ValidationError):
        _Priced(amount=Decimal("1.005"))


def test_to_inr_rounds_half_up() -> None:
    assert to_inr(Decimal("2.345")) == Decimal("2.35")
    assert to_inr(7) == Decimal("7.00")


def test_bbox_must_be_ordered_and_normalised() -> None:
    BoundingBox(page=0, x0=0.1, y0=0.1, x1=0.2, y1=0.2)
    with pytest.raises(ValidationError):
        BoundingBox(page=0, x0=0.3, y0=0.1, x1=0.2, y1=0.2)
    with pytest.raises(ValidationError):
        BoundingBox(page=0, x0=0.1, y0=0.1, x1=1.2, y1=0.2)


def test_bbox_iou() -> None:
    a = BoundingBox(page=0, x0=0.0, y0=0.0, x1=0.5, y1=0.5)
    b = BoundingBox(page=0, x0=0.25, y0=0.0, x1=0.75, y1=0.5)
    assert a.iou(a) == pytest.approx(1.0)
    assert a.iou(b) == pytest.approx(1 / 3)
    assert a.iou(b.model_copy(update={"page": 1})) == 0.0
