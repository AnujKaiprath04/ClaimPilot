"""Flatten a domain document into `(path, value)` pairs.

Paths match the ground-truth labels written by the synthetic generator
(`hospital_bill.line_items[3].amount`, `claim_form.patient.name`), so the eval
can compare field by field, and the UI can show one highlight per path.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from claimpilot.domain import DocumentType, canonical


def _walk(prefix: str, value: Any, out: list[tuple[str, Any]]) -> None:
    if isinstance(value, BaseModel):
        for name in type(value).model_fields:
            _walk(f"{prefix}.{name}", getattr(value, name), out)
    elif isinstance(value, tuple | list):
        for i, item in enumerate(value):
            _walk(f"{prefix}[{i}]", item, out)
    else:
        out.append((prefix, value))


def flatten(doc_type: DocumentType, doc: BaseModel) -> list[tuple[str, Any]]:
    """Leaf fields as (path, raw value); use `canonical(value)` for comparison."""
    out: list[tuple[str, Any]] = []
    _walk(doc_type.value, doc, out)
    return out


def flatten_canonical(doc_type: DocumentType, doc: BaseModel) -> dict[str, str]:
    return {path: canonical(v) for path, v in flatten(doc_type, doc)}
