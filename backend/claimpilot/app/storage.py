"""Uploaded documents on local disk (S3 in the AWS phase). Files are stored under
generated names, so a user-supplied file name never becomes a path."""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from pathlib import Path

ALLOWED = {
    ".pdf": "application/pdf",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
}
MAGIC = {
    ".pdf": (b"%PDF",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".png": (b"\x89PNG\r\n\x1a\n",),
}


class UploadRejectedError(ValueError):
    pass


def check_upload(file_name: str, data: bytes, max_bytes: int) -> tuple[str, str]:
    """Return (extension, mime type) or raise UploadRejectedError."""
    ext = Path(file_name).suffix.lower()
    if ext not in ALLOWED:
        raise UploadRejectedError(f"{file_name}: only PDF, JPEG and PNG files are accepted")
    if not data:
        raise UploadRejectedError(f"{file_name}: file is empty")
    if len(data) > max_bytes:
        raise UploadRejectedError(f"{file_name}: larger than {max_bytes // 1_000_000} MB")
    if not data.startswith(MAGIC[ext]):
        raise UploadRejectedError(f"{file_name}: content is not a valid {ext[1:].upper()} file")
    return ext, ALLOWED[ext]


def page_count(ext: str, data: bytes) -> int:
    if ext != ".pdf":
        return 1
    import pymupdf  # noqa: PLC0415

    with pymupdf.open(stream=data, filetype="pdf") as doc:  # type: ignore[no-untyped-call]
        return int(doc.page_count)


@dataclass(frozen=True, slots=True)
class DocumentStore:
    root: Path

    def save(self, claim_number: str, document_id: uuid.UUID, ext: str, data: bytes) -> Path:
        folder = self.root / claim_number
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{document_id}{ext}"
        path.write_bytes(data)
        return path

    @staticmethod
    def sha256(data: bytes) -> str:
        return hashlib.sha256(data).hexdigest()


def preview_png(path: str, mime: str, page: int = 0, zoom: float = 2.0) -> bytes:
    """One page as PNG, for the reviewer's document viewer (images pass through).

    Raises IndexError for a page the document does not have."""
    import pymupdf  # noqa: PLC0415

    if mime == "application/pdf":
        with pymupdf.open(path) as doc:  # type: ignore[no-untyped-call]
            if not 0 <= page < doc.page_count:
                raise IndexError(page)
            pix = doc[page].get_pixmap(matrix=pymupdf.Matrix(zoom, zoom))  # type: ignore[no-untyped-call]
            return bytes(pix.tobytes("png"))
    if page != 0:
        raise IndexError(page)
    with pymupdf.open(path) as doc:  # type: ignore[no-untyped-call]
        pix = doc[0].get_pixmap()
        return bytes(pix.tobytes("png"))
