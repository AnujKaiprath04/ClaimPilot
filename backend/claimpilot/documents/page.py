"""A page as positioned words, whatever its source (PDF text layer or OCR)."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from statistics import median

from claimpilot.domain import BoundingBox

COLUMN_GAP = 0.025
"""Horizontal gap (fraction of page width) that separates two table columns."""


class TextSource(StrEnum):
    PDF_TEXT = "pdf_text"
    OCR = "ocr"


@dataclass(frozen=True, slots=True)
class Word:
    text: str
    bbox: BoundingBox
    confidence: float = 1.0

    @property
    def yc(self) -> float:
        return (self.bbox.y0 + self.bbox.y1) / 2

    @property
    def height(self) -> float:
        return self.bbox.y1 - self.bbox.y0


@dataclass(frozen=True, slots=True)
class Line:
    words: tuple[Word, ...]

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)

    def layout_text(self) -> str:
        """Words joined with ' | ' where a wide gap suggests a new column."""
        parts: list[str] = []
        for i, w in enumerate(self.words):
            if i:
                gap = w.bbox.x0 - self.words[i - 1].bbox.x1
                parts.append(" | " if gap > COLUMN_GAP else " ")
            parts.append(w.text)
        return "".join(parts)


@dataclass
class Page:
    words: list[Word]
    source: TextSource
    width_px: int
    height_px: int
    image: bytes | None = None
    """JPEG/PNG bytes of the page, when we have (or rendered) one."""
    image_media_type: str = "image/jpeg"
    blur_score: float | None = None
    slope: float = 0.0
    """Text-line slope (dy/dx in normalised units) of a skewed scan; 0 for clean pages."""
    lines: list[Line] = field(init=False)

    def __post_init__(self) -> None:
        self.lines = group_lines(self.words, self.slope)

    @property
    def mean_confidence(self) -> float:
        if not self.words:
            return 0.0
        return sum(w.confidence for w in self.words) / len(self.words)

    def layout_text(self) -> str:
        return "\n".join(line.layout_text() for line in self.lines)


def group_lines(words: list[Word], slope: float = 0.0) -> list[Line]:
    """Cluster words into visual lines, then sort each line left to right.

    On a skewed scan a table row drifts up or down across the page, so words are
    compared on their de-skewed centre `yc - slope * xc` rather than raw `yc`.
    """
    if not words:
        return []

    def key(w: Word) -> float:
        return w.yc - slope * (w.bbox.x0 + w.bbox.x1) / 2

    # Boxes of a skewed scan are taller than the text; use the de-skewed height.
    tolerance = 0.45 * median(w.height for w in words)
    lines: list[list[Word]] = []
    centres: list[float] = []
    for w in sorted(words, key=lambda w: (key(w), w.bbox.x0)):
        if lines and abs(key(w) - centres[-1]) <= tolerance:
            lines[-1].append(w)
            centres[-1] = sum(key(x) for x in lines[-1]) / len(lines[-1])
        else:
            lines.append([w])
            centres.append(key(w))
    return [Line(tuple(sorted(ws, key=lambda w: w.bbox.x0))) for ws in lines]
