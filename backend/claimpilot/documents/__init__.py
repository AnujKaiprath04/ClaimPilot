"""Document loading: positioned words from PDF text layers or OCR."""

from claimpilot.documents.loader import (
    UnsupportedDocumentError,
    blur_score,
    load_bytes,
    load_document,
    load_image,
    load_pdf,
)
from claimpilot.documents.page import Line, Page, TextSource, Word, group_lines

__all__ = [
    "Line",
    "Page",
    "TextSource",
    "UnsupportedDocumentError",
    "Word",
    "blur_score",
    "group_lines",
    "load_bytes",
    "load_document",
    "load_image",
    "load_pdf",
]
