"""Receiving an upload, and serving one back, whichever store is configured.

Two jobs that every file route shares, kept here so the routes stay about their own
subject rather than about buffers and redirects.

**Receiving.** A browser's upload has to land on disk before it can be trusted: the
syllabus parser, PyMuPDF and Whisper all want a path, and the size limit has to be
enforced while reading rather than afterwards. So an upload is streamed to a temporary
file, validated there, and only then handed to the object store. The temporary file is
always removed.

**Serving.** What the database holds is a storage key. Rows written before this module
existed hold a filesystem path instead, so every read accepts both — a demo database
and a developer's laptop keep working without a migration, which is the point.
"""
from __future__ import annotations

import hashlib
import logging
import os
import tempfile
from contextlib import contextmanager
from collections.abc import Iterator
from pathlib import Path

from fastapi import HTTPException
from fastapi.responses import FileResponse, RedirectResponse, Response

from app.services.storage import Storage, StorageError, get_storage

logger = logging.getLogger(__name__)

# Where files used to be written, relative to the project root. A stored value under
# one of these is a path from before the storage seam, not a key.
LEGACY_ROOTS = ("uploads", "outputs", "debug_outputs", "syllabus_output")


@contextmanager
def received_upload(file, *, max_bytes: int, suffix: str,
                    too_large: str) -> Iterator[tuple[Path, int, str]]:
    """Stream an upload to a temporary file: its path, its size, its SHA-256.

    The size limit is enforced as the bytes arrive, so an oversized upload is refused
    after one megabyte rather than after all of it is on disk. The file is removed when
    the block ends, whatever happened inside it.
    """
    handle, name = tempfile.mkstemp(suffix=suffix)
    path = Path(name)
    size = 0
    digest = hashlib.sha256()
    try:
        with os.fdopen(handle, "wb") as buffer:
            while chunk := file.file.read(1024 * 1024):
                size += len(chunk)
                if size > max_bytes:
                    raise HTTPException(413, too_large)
                digest.update(chunk)
                buffer.write(chunk)
        yield path, size, digest.hexdigest()
    finally:
        # Cleanup must never replace the real error. A corrupt PDF makes PyMuPDF fail
        # inside `open`, and on Windows that can leave a handle on the file, so this
        # `unlink` raises PermissionError (WinError 32) from inside the caller's
        # `except` block — turning a clean 422 "The PDF is unreadable" into a 500 with
        # a stack trace. A leftover temporary file is worth far less than the right
        # status code.
        try:
            path.unlink(missing_ok=True)
        except OSError:
            logger.warning("Could not delete the temporary upload %s", path, exc_info=True)
        try:
            file.file.close()
        except Exception:  # noqa: BLE001 - closing a client's stream is best effort
            pass


def legacy_path(stored: str | None) -> Path | None:
    """The real file a pre-seam database row points at, if it is still there.

    Only values under the directories this project used to write to are accepted, and
    only when the file exists, so a key is never mistaken for a path.
    """
    if not stored:
        return None
    candidate = Path(stored)
    try:
        resolved = candidate.resolve()
    except OSError:
        return None
    for root in LEGACY_ROOTS:
        base = Path(root).resolve()
        if resolved.is_relative_to(base) and resolved.is_file():
            return resolved
    return None


def stored_file_available(stored: str | None, *, storage: Storage | None = None) -> bool:
    """Whether the bytes are still there, under either naming scheme.

    Used before offering a retry: a lecture whose recording has been purged by the
    retention sweep cannot be processed again, and saying so beats failing later.
    """
    if not stored:
        return False
    if legacy_path(stored) is not None:
        return True
    try:
        return (storage or get_storage()).exists(stored)
    except StorageError:
        return False


def file_for_processing(stored: str, *, suffix: str = ""):
    """The file itself, as a path, for a parser or a model to read.

    Returns a context manager: a legacy row yields the file where it already is, a key
    yields whatever the configured store provides — the real file on the local backend,
    a streamed temporary copy on an object store.
    """
    existing = legacy_path(stored)
    if existing is not None:
        return _already_here(existing)
    return get_storage().download(stored, suffix=suffix)


@contextmanager
def _already_here(path: Path) -> Iterator[Path]:
    yield path


def serve_stored_file(stored: str | None, *, filename: str, media_type: str,
                      missing: str, storage: Storage | None = None) -> Response:
    """Send the file to the browser, by whichever route the backend allows.

    A local file is served directly, as it always was. An object store is given a
    short-lived signed link and the browser is redirected to it, so a 40 MB recording
    never travels through the API process — which on a small hosted instance is the
    difference between working and falling over.

    The caller authorises first. This function decides *how* to deliver a file, never
    *whether* to.
    """
    if not stored:
        raise HTTPException(404, missing)
    existing = legacy_path(stored)
    if existing is not None:
        return FileResponse(existing, filename=filename, media_type=media_type)

    store = storage or get_storage()
    try:
        local = store.local_file(stored)
    except StorageError:
        # A stored value that points outside the storage root — an absolute path from
        # an older row, or a tampered one. Not a crash, and not a file we will serve.
        logger.warning("Refusing a stored value outside the storage root: %s", stored)
        raise HTTPException(404, missing) from None
    if local is not None:
        return FileResponse(local, filename=filename, media_type=media_type)
    try:
        url = store.read_url(stored, download_as=filename)
    except StorageError:
        logger.warning("Could not sign a link for %s", stored, exc_info=True)
        raise HTTPException(404, missing) from None
    # 307 so the method is preserved and the browser does not cache the signed link
    # as a permanent location for this route.
    return RedirectResponse(url, status_code=307)


def discard_stored_file(stored: str | None, *, storage: Storage | None = None) -> None:
    """Remove a stored object or a legacy file. Never raises: this is cleanup."""
    if not stored:
        return
    existing = legacy_path(stored)
    if existing is not None:
        try:
            existing.unlink(missing_ok=True)
        except OSError:
            logger.warning("Could not remove %s", existing, exc_info=True)
        return
    (storage or get_storage()).delete(stored)
