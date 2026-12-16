"""Receiving an upload and serving one back, for both naming schemes.

Every file route in the product now goes through this module, including the rows that
were written before it existed, so the compatibility cases matter as much as the new
ones.
"""
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from fastapi.responses import FileResponse, RedirectResponse

from app.services.storage import LocalStorage, StorageError
from app.services.stored_files import (
    discard_stored_file, file_for_processing, legacy_path, received_upload,
    serve_stored_file, stored_file_available,
)


def upload_of(payload: bytes):
    """Something shaped like Starlette's UploadFile, as the routes receive it."""
    return SimpleNamespace(file=BytesIO(payload))


# --- receiving -----------------------------------------------------------------------

def test_an_upload_is_streamed_measured_and_then_removed():
    kept = None
    with received_upload(upload_of(b"audio bytes"), max_bytes=1024, suffix=".wav",
                         too_large="too big") as (path, size, digest):
        assert path.read_bytes() == b"audio bytes"
        assert path.suffix == ".wav"
        assert size == 11
        assert len(digest) == 64
        kept = path
    # The temporary file never outlives the block.
    assert not kept.exists()


def test_an_oversized_upload_is_refused_while_it_arrives():
    # Larger than the limit, so the refusal happens during the read rather than after
    # the whole file is on disk.
    with pytest.raises(HTTPException) as error:
        with received_upload(upload_of(b"x" * 5000), max_bytes=1024, suffix=".pdf",
                             too_large="Too large") as _:
            pass
    assert error.value.status_code == 413
    assert error.value.detail == "Too large"


def test_cleanup_never_replaces_the_caller_s_error(monkeypatch):
    """A corrupt PDF leaves PyMuPDF holding the file on Windows, so unlink raises.

    That must not turn a clean 422 into a 500 from inside the caller's except block.
    """
    def refuse(*args, **kwargs):
        raise PermissionError("WinError 32")

    monkeypatch.setattr(Path, "unlink", refuse)
    with pytest.raises(ValueError, match="unreadable"):
        with received_upload(upload_of(b"%PDF-broken"), max_bytes=1024, suffix=".pdf",
                             too_large="too big"):
            raise ValueError("The PDF is unreadable or corrupt")


# --- recognising a pre-seam row --------------------------------------------------------

def test_legacy_paths_are_recognised_only_under_the_old_directories(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    outputs = tmp_path / "outputs"
    outputs.mkdir()
    old = outputs / "notes.pdf"
    old.write_bytes(b"%PDF")
    assert legacy_path(str(old)) == old.resolve()
    assert legacy_path("outputs/notes.pdf") == old.resolve()

    # Anywhere else is not a legacy file, whatever it claims.
    elsewhere = tmp_path / "private.pdf"
    elsewhere.write_bytes(b"%PDF")
    assert legacy_path(str(elsewhere)) is None
    # A key is never mistaken for a path.
    assert legacy_path("institutions/a/courses/b/notes.pdf") is None
    assert legacy_path(None) is None
    assert legacy_path("") is None
    # A legacy directory that no longer holds the file.
    assert legacy_path("outputs/gone.pdf") is None


# --- serving ---------------------------------------------------------------------------

def test_a_local_object_is_served_directly(tmp_path):
    store = LocalStorage(tmp_path)
    store.put("institutions/a/courses/b/notes.pdf", b"%PDF-1.7")
    response = serve_stored_file("institutions/a/courses/b/notes.pdf",
                                 filename="lecture.pdf", media_type="application/pdf",
                                 missing="gone", storage=store)
    assert isinstance(response, FileResponse)
    assert response.media_type == "application/pdf"


def test_an_object_store_redirects_to_a_signed_link():
    store = Mock()
    store.local_file.return_value = None
    store.read_url.return_value = "https://blob.example/signed?sig=1"
    response = serve_stored_file("institutions/a/courses/b/notes.pdf",
                                 filename="lecture.pdf", media_type="application/pdf",
                                 missing="gone", storage=store)
    assert isinstance(response, RedirectResponse)
    # 307 so the browser does not cache a short-lived link as this route's home.
    assert response.status_code == 307
    assert response.headers["location"] == "https://blob.example/signed?sig=1"
    # The download name travels with the link, so the file does not save as a key.
    assert store.read_url.call_args.kwargs["download_as"] == "lecture.pdf"


def test_a_legacy_row_is_still_served(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    outputs = tmp_path / "outputs"
    outputs.mkdir()
    (outputs / "old.pdf").write_bytes(b"%PDF")
    store = Mock()
    response = serve_stored_file("outputs/old.pdf", filename="old.pdf",
                                 media_type="application/pdf", missing="gone",
                                 storage=store)
    assert isinstance(response, FileResponse)
    # The object store was never consulted for a file that is already on disk.
    store.local_file.assert_not_called()


def test_missing_and_escaping_values_are_404_not_500(tmp_path):
    store = LocalStorage(tmp_path)
    for value in (None, ""):
        with pytest.raises(HTTPException) as error:
            serve_stored_file(value, filename="a.pdf", media_type="application/pdf",
                              missing="not here", storage=store)
        assert error.value.status_code == 404

    # An absolute path from an older row, or a tampered one: refused, not served.
    with pytest.raises(HTTPException) as error:
        serve_stored_file("/etc/passwd", filename="a.pdf",
                          media_type="application/pdf", missing="not here",
                          storage=store)
    assert error.value.status_code == 404

    # A provider that cannot sign is a missing file to the caller, not a crash.
    failing = Mock()
    failing.local_file.return_value = None
    failing.read_url.side_effect = StorageError("provider down")
    with pytest.raises(HTTPException) as error:
        serve_stored_file("a/b.pdf", filename="a.pdf", media_type="application/pdf",
                          missing="not here", storage=failing)
    assert error.value.status_code == 404


# --- processing and cleanup --------------------------------------------------------------

def test_file_for_processing_prefers_the_file_already_on_disk(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    (uploads / "lecture.wav").write_bytes(b"RIFF")
    with file_for_processing("uploads/lecture.wav") as path:
        assert path.read_bytes() == b"RIFF"
        kept = path
    # A legacy file is not a copy, so it is still there afterwards.
    assert kept.is_file()


def test_availability_covers_both_schemes(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    (uploads / "a.wav").write_bytes(b"RIFF")
    store = LocalStorage(tmp_path / "root")
    store.put("institutions/a/recordings/b.wav", b"RIFF")

    assert stored_file_available("uploads/a.wav", storage=store) is True
    assert stored_file_available("institutions/a/recordings/b.wav", storage=store) is True
    assert stored_file_available("institutions/a/recordings/gone.wav", storage=store) is False
    assert stored_file_available(None, storage=store) is False
    # A value that escapes the root answers "no" rather than raising.
    assert stored_file_available("/etc/passwd", storage=store) is False


def test_discarding_removes_either_kind_and_never_raises(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    legacy = uploads / "old.wav"
    legacy.write_bytes(b"RIFF")
    store = LocalStorage(tmp_path / "root")
    store.put("institutions/a/recordings/b.wav", b"RIFF")

    discard_stored_file("uploads/old.wav", storage=store)
    assert not legacy.exists()
    discard_stored_file("institutions/a/recordings/b.wav", storage=store)
    assert not store.exists("institutions/a/recordings/b.wav")
    # Cleanup of something that is not there, or cannot be addressed, is not an error.
    discard_stored_file(None, storage=store)
    discard_stored_file("institutions/a/recordings/b.wav", storage=store)
