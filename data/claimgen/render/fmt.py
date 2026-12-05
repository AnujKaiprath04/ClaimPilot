"""Formatting helpers: Indian number grouping and per-template date styles."""

from __future__ import annotations

from datetime import date

from claimpilot.domain.common import canonical
from claimpilot.domain.common import format_inr as inr

__all__ = ["DATE_STYLES", "canonical", "fmt_date", "inr"]

DATE_STYLES = ("%d/%m/%Y", "%d-%b-%Y", "%d.%m.%Y")


def fmt_date(d: date, style: int) -> str:
    return d.strftime(DATE_STYLES[style % len(DATE_STYLES)])
