"""Load an uploaded document into a `Page`: PDF text layer first, OCR for images.

Scanned PDFs (no text layer) are rasterised and OCR'd like images.
"""

from __future__ import annotations

import io
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
import pymupdf
from PIL import Image

from claimpilot.documents.page import Page, TextSource, Word
from claimpilot.domain import BoundingBox

RENDER_DPI = 150
MIN_TEXT_WORDS = 10
HORIZONTAL_TOLERANCE = 0.05
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff"}


class UnsupportedDocumentError(ValueError):
    pass


def _bbox(box: tuple[float, float, float, float], w: float, h: float) -> BoundingBox | None:
    x0, y0, x1, y1 = box
    nx0, ny0 = max(0.0, x0 / w), max(0.0, y0 / h)
    nx1, ny1 = min(1.0, x1 / w), min(1.0, y1 / h)
    if nx1 <= nx0 or ny1 <= ny0:
        return None
    return BoundingBox(page=0, x0=nx0, y0=ny0, x1=nx1, y1=ny1)


def blur_score(img: Image.Image) -> float:
    """Variance of the Laplacian on a grey image. Low means blurry (< ~100 is soft)."""
    grey = np.asarray(img.convert("L"), dtype=np.float64)
    lap = (
        -4 * grey[1:-1, 1:-1] + grey[:-2, 1:-1] + grey[2:, 1:-1] + grey[1:-1, :-2] + grey[1:-1, 2:]
    )
    return float(lap.var())


@lru_cache(maxsize=1)
def _ocr_engine() -> Any:
    from rapidocr import RapidOCR  # noqa: PLC0415 - heavy import, only when a scan arrives

    return RapidOCR(params={"Global.log_level": "warning"})


def ocr_words(img: Image.Image) -> tuple[list[Word], float]:
    """OCR an image into words plus the page's text slope.

    RapidOCR returns (possibly rotated) line quads; words within a line get
    horizontal extents proportional to their character offsets. The slope is the
    median top-edge slope of wide line boxes, in normalised page units.
    """
    w, h = img.size
    result = _ocr_engine()(np.asarray(img.convert("RGB")))
    if result.boxes is None:
        return [], 0.0
    words: list[Word] = []
    slopes: list[float] = []
    for quad, text, score in zip(result.boxes, result.txts, result.scores, strict=True):
        (ax, ay), (bx_, by) = (
            (float(quad[0][0]), float(quad[0][1])),
            (float(quad[1][0]), float(quad[1][1])),
        )
        if bx_ - ax > 0.1 * w:
            slopes.append(((by - ay) / h) / ((bx_ - ax) / w))
        xs, ys = [float(p[0]) for p in quad], [float(p[1]) for p in quad]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        tokens = str(text).split()
        n_chars = max(len(str(text)), 1)
        cursor = 0
        line_text = str(text)
        for tok in tokens:
            start = line_text.index(tok, cursor)
            end = start + len(tok)
            cursor = end
            left, right = x0 + (x1 - x0) * start / n_chars, x0 + (x1 - x0) * end / n_chars
            bx = _bbox((left, y0, right, y1), w, h)
            if bx:
                words.append(Word(tok, bx, float(score)))
    return words, float(np.median(slopes)) if slopes else 0.0


def _image_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def load_image(data: bytes) -> Page:
    img = Image.open(io.BytesIO(data))
    img.load()
    words, slope = ocr_words(img)
    return Page(
        words=words,
        source=TextSource.OCR,
        width_px=img.width,
        height_px=img.height,
        image=_image_bytes(img),
        blur_score=blur_score(img),
        slope=slope,
    )


def _pdf_words(page: Any, pw: float, ph: float) -> list[Word]:
    """Words from a PDF text layer, skipping rotated text (stamps, watermarks)."""
    words: list[Word] = []
    for block in page.get_text("rawdict")["blocks"]:
        for line in block.get("lines", []):
            dx, dy = line["dir"]
            if abs(dy) > HORIZONTAL_TOLERANCE or dx <= 0:
                continue
            for span in line["spans"]:
                current: list[dict[str, Any]] = []
                for ch in [*span["chars"], None]:
                    if ch is not None and not ch["c"].isspace():
                        current.append(ch)
                        continue
                    if current:
                        x0 = min(c["bbox"][0] for c in current)
                        y0 = min(c["bbox"][1] for c in current)
                        x1 = max(c["bbox"][2] for c in current)
                        y1 = max(c["bbox"][3] for c in current)
                        if bx := _bbox((x0, y0, x1, y1), pw, ph):
                            words.append(Word("".join(c["c"] for c in current), bx))
                        current = []
    return words


def load_pdf(data: bytes, *, render: bool = False) -> Page:
    """First page only: every claim document in this system is a single page."""
    with pymupdf.open(stream=data, filetype="pdf") as doc:  # type: ignore[no-untyped-call]
        if doc.page_count == 0:
            raise UnsupportedDocumentError("PDF has no pages")
        page = doc[0]
        pw, ph = page.rect.width, page.rect.height
        words = _pdf_words(page, pw, ph)
        if len(words) >= MIN_TEXT_WORDS and not render:
            return Page(
                words=words, source=TextSource.PDF_TEXT, width_px=int(pw), height_px=int(ph)
            )
        pix = page.get_pixmap(dpi=RENDER_DPI)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    if len(words) >= MIN_TEXT_WORDS:  # digital PDF, rendered only for the vision model
        return Page(
            words=words,
            source=TextSource.PDF_TEXT,
            width_px=img.width,
            height_px=img.height,
            image=_image_bytes(img),
            blur_score=blur_score(img),
        )
    ocr, slope = ocr_words(img)
    return Page(
        words=ocr,
        source=TextSource.OCR,
        width_px=img.width,
        height_px=img.height,
        image=_image_bytes(img),
        blur_score=blur_score(img),
        slope=slope,
    )


def load_bytes(data: bytes, filename: str, *, render: bool = False) -> Page:
    """Load an upload by its file name's extension. `render=True` also rasterises
    digital PDFs, so a vision model can be used as a fallback."""
    suffix = Path(filename).suffix.lower()
    if suffix == ".pdf":
        return load_pdf(data, render=render)
    if suffix in IMAGE_SUFFIXES:
        return load_image(data)
    raise UnsupportedDocumentError(f"unsupported file type: {suffix or filename!r}")


def load_document(path: Path, *, render: bool = False) -> Page:
    return load_bytes(path.read_bytes(), path.name, render=render)
