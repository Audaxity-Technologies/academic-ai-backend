"""The storage seam: keys, the local tree, and the blob backend with a stubbed SDK.

No network. The blob tests drive a fake bucket that mimics the Upstash SDK's surface,
so they check this module's behaviour rather than the provider's.
"""
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import pytest

from app.services.storage import (
    BlobStorage, LocalStorage, StorageError, build_key, build_storage, course_key,
    lecture_key, safe_segment,
)


# --- keys ---------------------------------------------------------------------------

def test_keys_cannot_climb_out_of_their_prefix():
    assert safe_segment("../../etc/passwd") == "etc-passwd"
    assert safe_segment("lecture 01.mp3") == "lecture-01.mp3"
    assert safe_segment("..") == "unnamed"
    assert safe_segment("") == "unnamed"
    # A filename from a browser cannot introduce a path separator.
    key = build_key("institutions", "a", "../../secret")
    assert ".." not in key
    assert key.count("/") == 2


def test_key_shapes_are_tenant_scoped():
    institution, course, lecture = uuid4(), uuid4(), uuid4()
    key = lecture_key(institution, course, lecture, "notes.pdf")
    assert key == (f"institutions/{institution}/courses/{course}"
                   f"/lectures/{lecture}/notes.pdf")
    # A teacher with no institution still gets a stable prefix rather than a blank one.
    assert lecture_key(None, course, lecture, "a.mp3").startswith(
        "institutions/independent/")
    assert course_key(institution, course, "syllabi", "s.pdf") == (
        f"institutions/{institution}/courses/{course}/syllabi/s.pdf")
    with pytest.raises(ValueError):
        build_key()


# --- local backend ------------------------------------------------------------------

def test_local_storage_round_trip(tmp_path):
    store = LocalStorage(tmp_path)
    key = store.put("courses/c1/notes.pdf", b"%PDF-1.7 hello")
    assert key == "courses/c1/notes.pdf"
    assert store.exists(key)
    assert store.get(key) == b"%PDF-1.7 hello"
    assert (tmp_path / "courses" / "c1" / "notes.pdf").is_file()
    store.delete(key)
    assert not store.exists(key)
    # Deleting something absent is not an error.
    store.delete(key)
    with pytest.raises(StorageError, match="No stored object"):
        store.get(key)


def test_local_storage_accepts_a_file_and_refuses_an_escaping_key(tmp_path):
    source = tmp_path / "source.bin"
    source.write_bytes(b"audio")
    store = LocalStorage(tmp_path / "root")
    store.put("lectures/l1/audio.webm", source)
    assert store.get("lectures/l1/audio.webm") == b"audio"
    # A key read from an old database row must not reach outside the root.
    for escaping in ("../outside.txt", "a/../../outside.txt"):
        with pytest.raises(StorageError, match="escapes the storage root"):
            store.get(escaping)


def test_local_download_hands_over_the_real_file(tmp_path):
    store = LocalStorage(tmp_path)
    store.put("l/a.wav", b"RIFF")
    with store.download("l/a.wav") as path:
        assert path.read_bytes() == b"RIFF"
        assert path.is_relative_to(tmp_path)
        kept = path
    # Local files outlive the block: the object is the file, not a copy of it.
    assert kept.is_file()
    with pytest.raises(StorageError):
        with store.download("missing"):
            pass


def test_local_read_url_is_served_by_the_api(tmp_path):
    store = LocalStorage(tmp_path)
    assert store.read_url("a/b.pdf") == "/api/v1/files/a/b.pdf"
    # No direct-to-storage upload without an object store.
    assert store.upload_url("a/b.pdf") is None


# --- blob backend ---------------------------------------------------------------------

def fake_bucket():
    bucket = Mock()
    # Matches the SDK: BlobDownload carries .content, and stream() is a context
    # manager yielding an object with .iter_bytes().
    bucket.get.return_value = Mock(content=b"stored")
    stream = Mock()
    stream.iter_bytes.return_value = iter([b"stor", b"ed"])
    bucket.stream.return_value.__enter__ = Mock(return_value=stream)
    bucket.stream.return_value.__exit__ = Mock(return_value=False)
    bucket.exists.return_value = True
    bucket.signed_read_url.return_value = Mock(url="https://blob.example/read?sig=1")
    bucket.signed_upload_url.return_value = Mock(
        url="https://blob.example/put?sig=2",
        headers={"content-type": "audio/mpeg", "content-length": "1024"},
        expires_at=None)
    return bucket


def blob_store(bucket):
    store = BlobStorage.__new__(BlobStorage)
    store._bucket = bucket
    return store


def test_blob_put_get_and_signed_links():
    bucket = fake_bucket()
    store = blob_store(bucket)

    assert store.put("k/a.pdf", b"bytes", content_type="application/pdf") == "k/a.pdf"
    assert bucket.put.call_args.args[0] == "k/a.pdf"
    assert bucket.put.call_args.kwargs["content_type"] == "application/pdf"
    assert store.get("k/a.pdf") == b"stored"
    assert store.exists("k/a.pdf") is True

    assert store.read_url("k/a.pdf") == "https://blob.example/read?sig=1"
    # Short-lived by default: a forwarded link stops working.
    assert bucket.signed_read_url.call_args.kwargs["expires_in"] == 300
    target = store.upload_url("k/a.mp3", content_type="audio/mpeg", size=1024)
    assert target.url == "https://blob.example/put?sig=2"
    assert target.key == "k/a.mp3"
    # The provider signs these headers, so they must reach the browser intact: sending
    # a hand-written content-type instead is a 403.
    assert target.headers == {"content-type": "audio/mpeg", "content-length": "1024"}
    assert bucket.signed_upload_url.call_args.kwargs["size"] == 1024


def test_blob_put_streams_a_local_file_rather_than_reading_it(tmp_path):
    """The client streams a Path in chunks; reading it first held a whole
    recording in memory (2026-12 audit)."""
    source = tmp_path / "deck.pptx"
    source.write_bytes(b"PK\x03\x04")
    bucket = fake_bucket()
    blob_store(bucket).put("k/deck.pptx", source)
    assert bucket.put.call_args.args[1] == source


def test_blob_download_writes_a_temporary_file_and_removes_it():
    store = blob_store(fake_bucket())
    with store.download("k/a.wav", suffix=".wav") as path:
        assert path.read_bytes() == b"stored"
        assert path.suffix == ".wav"
        temporary = path
    # Unlike the local backend, this copy is cleaned up.
    assert not temporary.exists()


def test_blob_failures_surface_except_for_cleanup():
    bucket = fake_bucket()
    store = blob_store(bucket)
    bucket.put.side_effect = RuntimeError("provider down")
    with pytest.raises(StorageError, match="Could not store"):
        store.put("k/a.pdf", b"x")
    bucket.get.side_effect = RuntimeError("provider down")
    with pytest.raises(StorageError, match="Could not read"):
        store.get("k/a.pdf")
    bucket.signed_read_url.side_effect = RuntimeError("provider down")
    with pytest.raises(StorageError, match="sign a read link"):
        store.read_url("k/a.pdf")
    # A failed delete is logged, not raised: cleanup must not fail the request.
    bucket.delete.side_effect = RuntimeError("provider down")
    store.delete("k/a.pdf")
    # Nor does a failed existence check.
    bucket.exists.side_effect = RuntimeError("provider down")
    assert store.exists("k/a.pdf") is False


# --- selection -------------------------------------------------------------------------

def test_backend_is_chosen_by_configuration(tmp_path):
    assert isinstance(build_storage("local", str(tmp_path)), LocalStorage)
    with pytest.raises(StorageError, match="Unknown STORAGE_BACKEND"):
        build_storage("s3")
