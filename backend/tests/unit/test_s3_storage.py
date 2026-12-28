"""S3Storage against botocore's Stubber: the request shapes the adapter sends, without a live MinIO.

This checks the adapter's calls and error mapping. It does not prove compatibility with a real
S3/MinIO server; that path runs only in the Docker Compose stack.
"""

from __future__ import annotations

import io

import pytest
from botocore.response import StreamingBody
from botocore.stub import Stubber

from app.adapters.storage import S3Storage, StorageError
from app.core.config import get_settings


@pytest.fixture
def s3(monkeypatch: pytest.MonkeyPatch) -> S3Storage:
    monkeypatch.setenv("STORAGE_BACKEND", "s3")
    monkeypatch.setenv("S3_ENDPOINT_URL", "http://minio.invalid:9000")
    monkeypatch.setenv("S3_ACCESS_KEY", "test")
    monkeypatch.setenv("S3_SECRET_KEY", "test-secret")
    get_settings.cache_clear()
    try:
        return S3Storage()
    finally:
        get_settings.cache_clear()


def test_put_get_roundtrip_uses_private_bucket_and_validated_key(s3: S3Storage) -> None:
    key = "ws/1b2c/doc/9f8e/original.pdf"
    with Stubber(s3.client) as stub:
        stub.add_response(
            "put_object",
            {},
            {"Bucket": "documind", "Key": key, "Body": b"%PDF-1.7", "ContentType": "application/pdf"},
        )
        stub.add_response(
            "get_object",
            {"Body": StreamingBody(io.BytesIO(b"%PDF-1.7"), 8)},
            {"Bucket": "documind", "Key": key},
        )
        s3.put(key, b"%PDF-1.7", "application/pdf")
        assert s3.get(key) == b"%PDF-1.7"
        stub.assert_no_pending_responses()


def test_missing_object_maps_to_storage_error(s3: S3Storage) -> None:
    with Stubber(s3.client) as stub:
        stub.add_client_error("get_object", service_error_code="NoSuchKey", http_status_code=404)
        with pytest.raises(StorageError):
            s3.get("ws/a/doc/b/original.pdf")


def test_traversal_keys_are_refused_before_any_request(s3: S3Storage) -> None:
    with Stubber(s3.client) as stub:  # no responses queued: any request would fail the test
        for bad in ("../etc/passwd", "/abs/key", "ws//double", "ws/a/../b"):
            with pytest.raises(StorageError):
                s3.put(bad, b"x", "text/plain")
        stub.assert_no_pending_responses()


def test_delete_prefix_deletes_every_listed_object(s3: S3Storage) -> None:
    prefix = "ws/a/doc/b/"
    with Stubber(s3.client) as stub:
        stub.add_response(
            "list_objects_v2",
            {"Contents": [{"Key": prefix + "original.pdf"}, {"Key": prefix + "pages/1.png"}], "IsTruncated": False},
            {"Bucket": "documind", "Prefix": prefix},
        )
        stub.add_response(
            "delete_objects",
            {"Deleted": [{"Key": prefix + "original.pdf"}, {"Key": prefix + "pages/1.png"}]},
            {
                "Bucket": "documind",
                "Delete": {
                    "Objects": [{"Key": prefix + "original.pdf"}, {"Key": prefix + "pages/1.png"}],
                    "Quiet": True,
                },
            },
        )
        assert s3.delete_prefix(prefix) == 2
        stub.assert_no_pending_responses()
