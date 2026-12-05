"""Document stores: local folder and S3 (against moto's in-memory S3)."""

from __future__ import annotations

import uuid
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

from claimpilot.app.storage import LocalDocumentStore, S3DocumentStore, make_store, preview_png
from claimpilot.config import Settings

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20


def test_local_store_round_trip(tmp_path: Path) -> None:
    store = LocalDocumentStore(tmp_path)
    doc = uuid.uuid4()
    uri = store.save("CP-1", doc, ".png", PNG)
    assert uri == str(tmp_path / "CP-1" / f"{doc}.png")
    assert store.read(uri) == PNG
    with store.local_copies([uri]) as local:
        assert local[uri] == Path(uri)


@mock_aws
def test_s3_store_round_trip() -> None:
    client = boto3.client("s3", region_name="ap-south-1")
    client.create_bucket(
        Bucket="docs", CreateBucketConfiguration={"LocationConstraint": "ap-south-1"}
    )
    store = S3DocumentStore("docs", "documents/", client)
    doc = uuid.uuid4()
    uri = store.save("CP-1", doc, ".png", PNG)
    assert uri == f"s3://docs/documents/CP-1/{doc}.png"
    head = client.head_object(Bucket="docs", Key=f"documents/CP-1/{doc}.png")
    assert head["ServerSideEncryption"] == "AES256"
    assert store.read(uri) == PNG
    with store.local_copies([uri]) as local:
        path = local[uri]
        # The file keeps its <document id>.<ext> name: results are matched to documents by it.
        assert path.name == f"{doc}.png" and path.read_bytes() == PNG
    assert not path.exists(), "temporary copies are deleted"
    with pytest.raises(ValueError):
        store.read("s3://another-bucket/x.png")


def test_make_store_picks_s3_when_a_bucket_is_set(tmp_path: Path) -> None:
    local = make_store(Settings.model_validate({"document_store_dir": str(tmp_path)}))
    assert isinstance(local, LocalDocumentStore)
    with mock_aws():
        s3 = make_store(Settings.model_validate({"document_store_bucket": "docs"}))
    assert isinstance(s3, S3DocumentStore) and s3.bucket == "docs"


def test_png_preview_passes_through() -> None:
    assert preview_png(PNG, "image/png") == PNG
    with pytest.raises(IndexError):
        preview_png(PNG, "image/png", page=1)
