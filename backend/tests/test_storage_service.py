"""Supabase Storage wrapper: uploads, signed URLs, deletes and paths."""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest


@pytest.fixture
def st(app):
    from app.services import storage_service
    return storage_service


@pytest.fixture
def bucket(st):
    """A fake Supabase client; `bucket` is what `storage.from_(BUCKET)` returns."""
    sb = MagicMock()
    b = sb.storage.from_.return_value
    b.get_public_url.return_value = "https://cdn/x"
    b.create_signed_url.return_value = {"signedURL": "https://cdn/x?token=1"}
    with patch.object(st, "_supabase", sb):
        yield b
    sb.storage.from_.assert_called_with(st.BUCKET)


def test_client_is_created_once(st):
    with patch.object(st, "_supabase", None), patch.object(st, "create_client", MagicMock()) as cc:
        first = st.get_supabase()
        assert st.get_supabase() is first
    cc.assert_called_once_with(st.settings.supabase_url, st.settings.supabase_service_key)


@pytest.mark.parametrize("path, given, expected", [
    ("books/1/exports/a.pdf", None, "application/pdf"),
    ("assets/a.png", None, "image/png"),
    ("assets/sin-extension", None, "application/octet-stream"),
    ("assets/a.png", "image/webp", "image/webp"),
], ids=["pdf", "png", "unknown", "explicit"])
def test_upload_bytes_sets_content_type_and_returns_public_url(st, bucket, path, given, expected):
    assert st.upload_bytes(b"data", path, given) == "https://cdn/x"
    kwargs = bucket.upload.call_args.kwargs
    assert kwargs["path"] == path and kwargs["file"] == b"data"
    assert kwargs["file_options"] == {"content-type": expected, "upsert": "true"}
    bucket.get_public_url.assert_called_once_with(path)


def test_upload_file_reads_the_local_file(st, bucket, tmp_path):
    f = tmp_path / "doc.pdf"
    f.write_bytes(b"%PDF")
    st.upload_file(str(f), "books/1/exports/doc.pdf")
    kwargs = bucket.upload.call_args.kwargs
    assert kwargs["file"] == b"%PDF"
    assert kwargs["file_options"]["content-type"] == "application/pdf"


def test_signed_url_and_delete(st, bucket):
    assert st.get_signed_url("a/b.pdf", 60) == "https://cdn/x?token=1"
    bucket.create_signed_url.assert_called_once_with("a/b.pdf", 60)
    st.delete_file("a/b.pdf")
    bucket.remove.assert_called_once_with(["a/b.pdf"])


def test_path_builders(st):
    assert st.book_export_path("b1", "x.pdf") == "books/b1/exports/x.pdf"
    assert st.proposal_path("p1", "x.docx") == "proposals/p1/x.docx"
    assert st.asset_path("a1", "png") == "assets/a1.png"
    assert st.image_path("a1") == "images/a1.png"
    assert st.StorageService.asset_path("a1", "x.png") == "assets/a1/x.png"


@pytest.mark.asyncio
async def test_async_facade_runs_the_sync_helpers(st, bucket):
    svc = st.StorageService()
    assert await svc.upload_bytes("a/x.png", b"1") == "https://cdn/x"
    assert await svc.upload_file("a/y.png", b"2", "image/png") == "https://cdn/x"
    assert await svc.get_signed_url("a/x.png", expires_in=5) == "https://cdn/x?token=1"
    await svc.delete_file("a/x.png")
    assert bucket.upload.call_count == 2
    bucket.create_signed_url.assert_called_once_with("a/x.png", 5)
    bucket.remove.assert_called_once_with(["a/x.png"])
