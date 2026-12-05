"""Formatting helpers: Indian number grouping and per-template date styles."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

DATE_STYLES = ("%d/%m/%Y", "%d-%b-%Y", "%d.%m.%Y")


def inr(amount: Decimal) -> str:
    """Format with Indian digit grouping: 1234567.5 -> '12,34,567.50'."""
    sign = "-" if amount < 0 else ""
    whole, frac = f"{abs(amount):.2f}".split(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups: list[str] = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join([*groups, tail])
    return f"{sign}{whole}.{frac}"


def fmt_date(d: date, style: int) -> str:
    return d.strftime(DATE_STYLES[style % len(DATE_STYLES)])


def canonical(value: object) -> str:
    """The string stored as ground truth for a field (ISO dates, plain decimals)."""
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return f"{value:.2f}"
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)
