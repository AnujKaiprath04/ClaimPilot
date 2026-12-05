"""Small builders shared by tests."""

from __future__ import annotations

from claimpilot.documents import Page, TextSource, Word
from claimpilot.domain import BoundingBox

CHAR_W = 0.008
LINE_H = 0.012


def make_page(
    text: str,
    *,
    source: TextSource = TextSource.PDF_TEXT,
    confidence: float = 1.0,
    image: bytes | None = None,
) -> Page:
    """A page from plain text. ' | ' inside a line starts a new column (a wide gap)."""
    words: list[Word] = []
    for row, line in enumerate(text.strip("\n").splitlines()):
        y0 = 0.05 + row * 0.02
        x = 0.05
        for ci, column in enumerate(line.split(" | ")):
            if ci:
                x += 0.08
            for token in column.split():
                w = len(token) * CHAR_W
                words.append(
                    Word(
                        token,
                        BoundingBox(page=0, x0=x, y0=y0, x1=x + w, y1=y0 + LINE_H),
                        confidence,
                    )
                )
                x += w + CHAR_W
    return Page(words=words, source=source, width_px=1000, height_px=1400, image=image)
