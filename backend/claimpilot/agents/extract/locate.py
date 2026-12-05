"""Find where each extracted value is printed, so the reviewer UI can highlight it.

The LLM returns values, not coordinates. This module searches the page's
positioned words for each value in the forms it is likely printed in (three
date styles, Indian digit grouping, "Yes"/"No", capitalised gender) and
returns a bounding box. When a value appears more than once, the copy nearest
its label wins ("Date of Admission" for `admission_date`); line-item numbers
are only searched on the row of their own description.

A value that cannot be found on the page is a signal in itself: the field's
confidence drops and the reviewer is asked to check it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from difflib import SequenceMatcher
from enum import StrEnum
from typing import Any

from claimpilot.documents.page import Page, Word
from claimpilot.domain import BoundingBox, format_inr

DATE_PRINT_FORMATS = ("%d/%m/%Y", "%d-%b-%Y", "%d.%m.%Y", "%Y-%m-%d", "%d-%m-%Y")
FUZZY_MIN = 0.8
PARTIAL_SCORE = 0.95
ROW_FIELD_RE = re.compile(r"\.line_items\[(\d+)\]\.(\w+)$")

LABEL_HINTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("claim_number", ("intimation", "claim no")),
    ("policy_number", ("policy",)),
    ("member_id", ("member",)),
    ("patient.name", ("patient",)),
    ("patient_name", ("patient",)),
    ("gender", ("gender", "sex")),
    ("date_of_birth", ("birth",)),
    ("phone", ("mobile", "phone")),
    ("claim_form.hospital_name", ("hospital",)),
    ("admission_date", ("admission",)),
    ("discharge_date", ("discharge",)),
    ("bill_date", ("bill date",)),
    ("bill_number", ("bill no",)),
    ("submitted_on", ("submission",)),
    ("diagnosis", ("diagnosis",)),
    ("claimed_amount", ("claimed",)),
    ("is_accident", ("accident",)),
    ("gross_amount", ("gross",)),
    ("discount", ("discount",)),
    ("net_amount", ("net",)),
    ("patient_age", ("age",)),
    ("icd10_code", ("icd",)),
    ("condition_at_discharge", ("condition",)),
    ("procedures", ("procedure",)),
)


class MatchKind(StrEnum):
    EXACT = "exact"
    FUZZY = "fuzzy"
    PARTIAL = "partial"


@dataclass(frozen=True, slots=True)
class Location:
    bbox: BoundingBox
    score: float
    """1.0 for an exact match, lower for fuzzy (OCR-misread) or partial-word matches."""
    word_confidence: float
    """Mean OCR confidence of the matched words (1.0 for a PDF text layer)."""
    kind: MatchKind

    @property
    def confidence(self) -> float:
        return self.score * self.word_confidence


@dataclass(frozen=True, slots=True)
class _Pos:
    line: int
    idx: int
    word: Word


@dataclass(frozen=True, slots=True)
class _Match:
    positions: tuple[_Pos, ...]
    score: float
    kind: MatchKind
    bbox: BoundingBox

    @property
    def x0(self) -> float:
        return self.bbox.x0


def norm(token: str) -> str:
    return re.sub(r"[^0-9a-z./+-]", "", token.casefold()).strip(".")


def printed_variants(path: str, value: Any) -> list[list[str]]:  # noqa: PLR0911
    """Token sequences a value is likely printed as."""
    if isinstance(value, bool):
        return [["yes"]] if value else [["no"]]
    if isinstance(value, date):
        out = [[value.strftime(f)] for f in DATE_PRINT_FORMATS]
        out.append(value.strftime("%d %b %Y").split())
        return out
    if isinstance(value, Decimal):
        forms = {format_inr(value), f"{value:.2f}"}
        if value == value.to_integral_value():
            forms |= {format_inr(value).removesuffix(".00"), f"{value:.0f}"}
        return [[f] for f in sorted(forms, key=len, reverse=True)]
    if isinstance(value, int):
        if path.endswith("age"):
            return [[str(value), "Years"], [str(value), "Yrs"], [str(value)]]
        return [[str(value)]]
    text = str(value).strip()
    if not text:
        return []
    return [text.split()]


def _token_score(expected: str, actual: str) -> float:
    e, a = norm(expected), norm(actual)
    if not e:  # punctuation-only token such as "&" or "-"
        return 1.0 if expected.strip() == actual.strip() else 0.0
    if e == a:
        return 1.0
    if any(ch.isdigit() for ch in e):
        return 1.0 if e.replace(",", "") == a.replace(",", "") else 0.0
    if len(e) < 4:
        return 0.0
    ratio = SequenceMatcher(None, e, a).ratio()
    return ratio if ratio >= FUZZY_MIN else 0.0


def _union(boxes: list[BoundingBox]) -> BoundingBox:
    return BoundingBox(
        page=boxes[0].page,
        x0=min(b.x0 for b in boxes),
        y0=min(b.y0 for b in boxes),
        x1=max(b.x1 for b in boxes),
        y1=max(b.y1 for b in boxes),
    )


def _sub_box(word: Word, start: int, end: int) -> BoundingBox:
    """The part of a word's box covering characters [start, end)."""
    n = max(len(word.text), 1)
    b = word.bbox
    w = b.x1 - b.x0
    return BoundingBox(
        page=b.page,
        x0=b.x0 + w * start / n,
        y0=b.y0,
        x1=b.x0 + w * max(end, start + 1) / n,
        y1=b.y1,
    )


def _stream(page: Page, lines: list[int] | None) -> list[_Pos]:
    idx = range(len(page.lines)) if lines is None else lines
    return [_Pos(li, wi, w) for li in idx for wi, w in enumerate(page.lines[li].words)]


def _find(page: Page, tokens: list[str], lines: list[int] | None = None) -> list[_Match]:
    stream = _stream(page, lines)
    n = len(tokens)
    matches: list[_Match] = []
    for start in range(len(stream) - n + 1):
        window = stream[start : start + n]
        scores = [_token_score(t, p.word.text) for t, p in zip(tokens, window, strict=True)]
        if all(s > 0 for s in scores):
            score = sum(scores) / n
            kind = MatchKind.EXACT if score == 1.0 else MatchKind.FUZZY
            matches.append(
                _Match(tuple(window), score, kind, _union([p.word.bbox for p in window]))
            )
    if matches or n != 1:
        return matches
    needle = norm(tokens[0])
    if len(needle) < 3:
        return []
    for p in stream:  # value printed glued to its label, e.g. "ICD-10:N20.1"
        hay = p.word.text.casefold()
        at = hay.find(tokens[0].casefold())
        if at >= 0 and len(hay) > len(needle):
            matches.append(
                _Match(
                    (p,),
                    PARTIAL_SCORE,
                    MatchKind.PARTIAL,
                    _sub_box(p.word, at, at + len(tokens[0])),
                )
            )
    return matches


def _labels_for(path: str) -> tuple[str, ...]:
    return next(
        (
            labels
            for suffix, labels in LABEL_HINTS
            if path.endswith(suffix) or re.sub(r"\[\d+\]$", "", path).endswith(suffix)
        ),
        (),
    )


def _label_distance(page: Page, m: _Match, labels: tuple[str, ...]) -> float:
    """Smaller is better: a label just left of the value on the same line, else
    a label on the line above, else reading order."""
    first = m.positions[0]
    best = 10.0 + first.line * 0.01 + first.word.bbox.x0 * 0.001
    for label in labels:
        for li in (first.line, first.line - 1):
            if li < 0:
                continue
            line = page.lines[li]
            text = line.text.casefold()
            for lm in re.finditer(re.escape(label), text):
                end_word = text[: lm.end()].count(" ")
                label_x1 = line.words[min(end_word, len(line.words) - 1)].bbox.x1
                if li == first.line:
                    if label_x1 <= m.x0 + 0.005:
                        best = min(best, m.x0 - label_x1)
                else:
                    best = min(best, 1.0 + abs(m.x0 - line.words[0].bbox.x0))
    return best


def _to_location(m: _Match) -> Location:
    conf = sum(p.word.confidence for p in m.positions) / len(m.positions)
    return Location(m.bbox, m.score, conf, m.kind)


def _best(page: Page, path: str, value: Any, lines: list[int] | None = None) -> _Match | None:
    labels = _labels_for(path)
    for tokens in printed_variants(path, value):
        found = _find(page, tokens, lines)
        if found:
            return min(
                found,
                key=lambda m: (
                    _label_distance(page, m, labels)
                    if labels
                    else m.positions[0].line + m.x0 * 0.001,
                    -m.score,
                ),
            )
    return None


def locate(page: Page, fields: list[tuple[str, Any]]) -> dict[str, Location | None]:
    """Locate every field on its page. `fields` are (path, raw value) pairs."""
    out: dict[str, Location | None] = {}
    rows: dict[str, _Match | None] = {}
    for path, value in fields:
        if (rm := ROW_FIELD_RE.search(path)) and rm.group(2) == "description":
            m = _best(page, path, value)
            rows[path.rsplit(".", 1)[0]] = m
            out[path] = _to_location(m) if m else None
    for path, value in fields:
        rm = ROW_FIELD_RE.search(path)
        if rm and rm.group(2) == "description":
            continue
        if rm is None:
            m = _best(page, path, value)
            out[path] = _to_location(m) if m else None
            continue
        desc = rows.get(path.rsplit(".", 1)[0])
        if desc is None or rm.group(2) == "category":
            out[path] = None
            continue
        row_lines = sorted({p.line for p in desc.positions})
        right_of = desc.bbox.x1
        found = [
            m
            for tokens in printed_variants(path, value)
            for m in _find(page, tokens, row_lines)
            if m.x0 >= right_of - 0.002
        ]
        if not found:
            out[path] = None
            continue
        pick = (
            max(found, key=lambda m: m.x0)
            if rm.group(2) == "amount"
            else min(found, key=lambda m: m.x0)
        )
        out[path] = _to_location(pick)
    return out
