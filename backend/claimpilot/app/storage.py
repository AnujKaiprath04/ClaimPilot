"""Uploaded documents: a local folder in development, S3 on AWS. Files are stored
under generated names, so a user-supplied file name never becomes a path."""

from __future__ import annotations

import hashlib
import tempfile
import uuid
from collections.abc import Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from claimpilot.config import Settings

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


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class DocumentStore(Protocol):
    """Where uploaded documents live. `save` returns a URI stored on the document row."""

    def save(self, claim_number: str, document_id: uuid.UUID, ext: str, data: bytes) -> str: ...
    def read(self, uri: str) -> bytes: ...
    def local_copies(self, uris: Sequence[str]) -> AbstractContextManager[dict[str, Path]]: ...


@dataclass(frozen=True, slots=True)
class LocalDocumentStore:
    """A folder on disk (local development). URIs are plain file paths."""

    root: Path

    def save(self, claim_number: str, document_id: uuid.UUID, ext: str, data: bytes) -> str:
        folder = self.root / claim_number
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{document_id}{ext}"
        path.write_bytes(data)
        return str(path)

    def read(self, uri: str) -> bytes:
        return Path(uri).read_bytes()

    @contextmanager
    def local_copies(self, uris: Sequence[str]) -> Iterator[dict[str, Path]]:
        yield {u: Path(u) for u in uris}


@dataclass(frozen=True, slots=True)
class S3DocumentStore:
    """An S3 bucket (AWS). Objects are encrypted at rest (SSE-S3 by default, or the
    bucket's KMS key) and keyed `<prefix><claim number>/<document id><ext>`."""

    bucket: str
    prefix: str
    client: Any  # boto3 S3 client

    @classmethod
    def from_settings(cls, settings: Settings) -> S3DocumentStore:
        import boto3  # noqa: PLC0415

        if not settings.document_store_bucket:
            raise ValueError("DOCUMENT_STORE_BUCKET is not set")
        client = boto3.client("s3", region_name=settings.aws_region)
        return cls(settings.document_store_bucket, settings.document_store_prefix, client)

    def save(self, claim_number: str, document_id: uuid.UUID, ext: str, data: bytes) -> str:
        key = f"{self.prefix}{claim_number}/{document_id}{ext}"
        self.client.put_object(
            Bucket=self.bucket, Key=key, Body=data, ServerSideEncryption="AES256"
        )
        return f"s3://{self.bucket}/{key}"

    def _key(self, uri: str) -> str:
        head = f"s3://{self.bucket}/"
        if not uri.startswith(head):
            raise ValueError(f"not a document in this store: {uri}")
        return uri[len(head) :]

    def read(self, uri: str) -> bytes:
        body = self.client.get_object(Bucket=self.bucket, Key=self._key(uri))["Body"]
        return bytes(body.read())

    @contextmanager
    def local_copies(self, uris: Sequence[str]) -> Iterator[dict[str, Path]]:
        """Download to a private temporary folder for OCR; deleted afterwards. The file
        names stay `<document id><ext>`, which is how results are matched to documents."""
        with tempfile.TemporaryDirectory(prefix="claimpilot-") as tmp:
            out = {}
            for uri in uris:
                path = Path(tmp) / Path(self._key(uri)).name
                path.write_bytes(self.read(uri))
                out[uri] = path
            yield out


def make_store(settings: Settings) -> DocumentStore:
    if settings.document_store_bucket:
        return S3DocumentStore.from_settings(settings)
    return LocalDocumentStore(Path(settings.document_store_dir))


def preview_png(data: bytes, mime: str, page: int = 0, zoom: float = 2.0) -> bytes:
    """One page as PNG, for the reviewer's document viewer (images pass through).

    Raises IndexError for a page the document does not have."""
    import pymupdf  # noqa: PLC0415

    if mime == "application/pdf":
        with pymupdf.open(stream=data, filetype="pdf") as doc:  # type: ignore[no-untyped-call]
            if not 0 <= page < doc.page_count:
                raise IndexError(page)
            pix = doc[page].get_pixmap(matrix=pymupdf.Matrix(zoom, zoom))  # type: ignore[no-untyped-call]
            return bytes(pix.tobytes("png"))
    if page != 0:
        raise IndexError(page)
    if mime == "image/png":
        return data
    with pymupdf.open(stream=data, filetype="jpeg") as doc:  # type: ignore[no-untyped-call]
        pix = doc[0].get_pixmap()
        return bytes(pix.tobytes("png"))
