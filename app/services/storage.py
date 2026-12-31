"""Where lecture audio, syllabi and generated documents live.

Until now these were plain paths under `uploads/`, `outputs/` and `debug_outputs/`.
That works when one machine serves the API, runs the worker and holds the disk. It
stops working for two independent reasons as soon as the deployment splits:

  * a hosted API's filesystem is temporary, so a notes PDF written today is gone after
    the next deploy, restart or wake-from-sleep;
  * the API and the AI worker are no longer the same machine, so a path written by one
    means nothing to the other.

This module is the seam. Call sites ask for a *key* — a stable, tenant-scoped string
like `institutions/<id>/courses/<id>/lectures/<id>/notes.pdf` — and never for a path.
Which store backs those keys is one setting.

Two backends:

  local         the directory tree the project already used, unchanged on disk, so a
                laptop and the existing single-server deployment keep working exactly
                as before and `STORAGE_BACKEND=local` is a complete rollback.
  upstash_blob  object storage reached over HTTPS with a bucket token.

Deliberately *not* an S3 client. Upstash Blob's own Python SDK issues the short-lived
signed URLs this product needs, and its documentation says not to presign with the S3
credential it can hand out. Swapping in R2 or S3 later means adding a third backend
here; no call site changes, which is the point of the seam.
"""
from __future__ import annotations

import logging
import os
import shutil
import tempfile
from abc import ABC, abstractmethod
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from uuid import UUID

from app.core.config import settings

logger = logging.getLogger(__name__)

# Signed links are short on purpose: a link to a lecture recording that keeps working
# is a link that can be forwarded. Upstash caps these at ten minutes in any case.
READ_URL_SECONDS = 300
UPLOAD_URL_SECONDS = 600

# A key is built from identifiers the API already checked the caller may see. It is
# never parsed to decide access: authorisation happens before a key is minted, and
# again before one is read. The prefix exists so one institution's objects are
# separable for retention, export and deletion, not as a security boundary.
SAFE_SEGMENT = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_.")


class StorageError(RuntimeError):
    """The object store could not satisfy the request."""


@dataclass(frozen=True)
class UploadTarget:
    """Everything a browser needs to PUT one file straight to the object store.

    `headers` is not advice. The provider signs them, so a client that adds, drops or
    changes one gets a 403 rather than an upload — which is exactly what happened the
    first time this was tried with a hand-written content-type.
    """
    url: str
    headers: dict[str, str]
    key: str
    expires_at: datetime | None = None


def safe_segment(value: str) -> str:
    """One path segment with nothing in it that could climb out of its prefix."""
    cleaned = "".join(character if character in SAFE_SEGMENT else "-"
                      for character in str(value))
    cleaned = cleaned.strip(".-") or "unnamed"
    return cleaned[:120]


def build_key(*parts: str | UUID) -> str:
    """Join identifiers into a storage key.

    Every segment is sanitised, so a filename that arrived from a browser cannot
    introduce `..` or an absolute path.
    """
    segments = [safe_segment(part) for part in parts if part not in (None, "")]
    if not segments:
        raise ValueError("A storage key needs at least one segment")
    return "/".join(segments)


def lecture_key(institution_id, course_id, lecture_id, filename: str) -> str:
    """The agreed shape for anything belonging to one lecture."""
    return build_key("institutions", institution_id or "independent", "courses",
                     course_id, "lectures", lecture_id, filename)


def course_key(institution_id, course_id, kind: str, filename: str) -> str:
    """Syllabi, question papers and other course-level documents."""
    return build_key("institutions", institution_id or "independent", "courses",
                     course_id, kind, filename)


class Storage(ABC):
    """What a call site may ask of the object store."""

    @abstractmethod
    def put(self, key: str, data: bytes | Path, *, content_type: str | None = None) -> str:
        """Store bytes, or the contents of a local file, and return the key."""

    @abstractmethod
    def get(self, key: str) -> bytes:
        """The whole object. Use `download` for anything large."""

    @abstractmethod
    def exists(self, key: str) -> bool: ...

    def local_file(self, key: str) -> Path | None:
        """A durable path on this machine, when the backend has one.

        Only the local backend does. It exists so a download endpoint can serve the
        file directly instead of redirecting, and so the single-server deployment
        keeps behaving exactly as it did. `download()` is the one to use for
        processing; this is for serving.
        """
        return None

    @abstractmethod
    def delete(self, key: str) -> None:
        """Remove the object. Removing one that is not there is not an error."""

    @abstractmethod
    def read_url(self, key: str, *, seconds: int = READ_URL_SECONDS,
                 download_as: str | None = None) -> str:
        """A short-lived link the browser may follow.

        The caller must have authorised the request first: this mints a link, it does
        not decide who may have one.
        """

    @abstractmethod
    def upload_url(self, key: str, *, content_type: str | None = None,
                   size: int | None = None,
                   seconds: int = UPLOAD_URL_SECONDS) -> "UploadTarget | None":
        """Where the browser may PUT a file directly, so a 100 MB recording does not
        travel through the API. None when the backend has no such thing.
        """

    @contextmanager
    def download(self, key: str, suffix: str = "") -> Iterator[Path]:
        """The object as a real file on this machine, removed afterwards.

        Whisper, PyMuPDF and python-pptx all want a path, so the worker needs this
        even though nothing else does.
        """
        handle, name = tempfile.mkstemp(suffix=suffix)
        path = Path(name)
        try:
            with os.fdopen(handle, "wb") as file:
                file.write(self.get(key))
            yield path
        finally:
            path.unlink(missing_ok=True)


class LocalStorage(Storage):
    """The directory tree this project has always used.

    Keys become paths under one root. `STORAGE_BACKEND=local` is therefore both the
    laptop default and the rollback from any cloud deployment.
    """

    def __init__(self, root: Path | str = "storage"):
        # Kept unresolved. A relative root is resolved per call, against the working
        # directory as it is then, so the one cached instance cannot keep pointing at
        # a directory the process has since left.
        self._root = Path(root)

    @property
    def root(self) -> Path:
        return self._root.resolve()

    def _path(self, key: str) -> Path:
        root = self.root
        path = (root / key).resolve()
        # Keys are sanitised when built, but a key may also arrive from the database,
        # written by an older version. Refuse anything that leaves the root.
        if not path.is_relative_to(root):
            raise StorageError(f"Refusing a key that escapes the storage root: {key!r}")
        return path

    def put(self, key: str, data: bytes | Path, *, content_type: str | None = None) -> str:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, Path):
            shutil.copyfile(data, path)
        else:
            path.write_bytes(data)
        return key

    def get(self, key: str) -> bytes:
        try:
            return self._path(key).read_bytes()
        except FileNotFoundError as error:
            raise StorageError(f"No stored object for {key!r}") from error

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def local_file(self, key: str) -> Path | None:
        path = self._path(key)
        return path if path.is_file() else None

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def read_url(self, key: str, *, seconds: int = READ_URL_SECONDS,
                 download_as: str | None = None) -> str:
        # No object store to redirect to: the API serves these itself, as it always has.
        return f"/api/v1/files/{key}"

    def upload_url(self, key: str, *, content_type: str | None = None,
                   size: int | None = None,
                   seconds: int = UPLOAD_URL_SECONDS) -> UploadTarget | None:
        # Nothing to upload to directly: the API receives the file, as it always has.
        return None

    @contextmanager
    def download(self, key: str, suffix: str = "") -> Iterator[Path]:
        """The file is already on this machine, so hand over the real path.

        No copy and no delete: the object outlives the caller here, unlike the
        temporary file the base implementation makes.
        """
        path = self._path(key)
        if not path.is_file():
            raise StorageError(f"No stored object for {key!r}")
        yield path


class BlobStorage(Storage):
    """Upstash Blob, reached with the bucket token.

    The bucket is private, so nothing has a durable public URL and every read goes
    through a signed link that expires.
    """

    def __init__(self, token: str | None = None):
        from upstash_blob import Bucket

        if token:
            self._bucket = Bucket(token)
        else:
            # Reads UPSTASH_BLOB_TOKEN. Raises here, at construction, rather than
            # inside the first upload a teacher attempts.
            self._bucket = Bucket.from_env()

    def put(self, key: str, data: bytes | Path, *, content_type: str | None = None) -> str:
        # A Path goes to the client as a Path, which streams it in 64 KiB chunks.
        # Reading it first held a whole recording (up to 250 MB) in memory, which
        # on a 512 MB instance is the difference between an upload and a crash.
        try:
            self._bucket.put(key, data, content_type=content_type)
        except Exception as error:
            raise StorageError(f"Could not store {key!r}") from error
        return key

    def get(self, key: str) -> bytes:
        try:
            return self._bucket.get(key).content
        except Exception as error:
            raise StorageError(f"Could not read {key!r}") from error

    @contextmanager
    def download(self, key: str, suffix: str = "") -> Iterator[Path]:
        """Stream the object to a temporary file, rather than holding it in memory.

        A lecture recording can be 100 MB, and the worker only ever wants a path to
        hand to Whisper. Streaming keeps the worker's footprint flat.
        """
        handle, name = tempfile.mkstemp(suffix=suffix)
        path = Path(name)
        try:
            with os.fdopen(handle, "wb") as file:
                try:
                    with self._bucket.stream(key) as stream:
                        for chunk in stream.iter_bytes():
                            file.write(chunk)
                except Exception as error:
                    raise StorageError(f"Could not read {key!r}") from error
            yield path
        finally:
            path.unlink(missing_ok=True)

    def exists(self, key: str) -> bool:
        try:
            return self._bucket.exists(key)
        except Exception:
            logger.warning("Could not check whether %s exists", key, exc_info=True)
            return False

    def delete(self, key: str) -> None:
        try:
            self._bucket.delete(key)
        except Exception:
            # Deletion is cleanup. A failure here must not fail the request that
            # triggered it; the retention sweep will find the object again.
            logger.warning("Could not delete %s", key, exc_info=True)

    def read_url(self, key: str, *, seconds: int = READ_URL_SECONDS,
                 download_as: str | None = None) -> str:
        try:
            signed = self._bucket.signed_read_url(
                key, expires_in=seconds, download_as=download_as)
        except Exception as error:
            raise StorageError(f"Could not sign a read link for {key!r}") from error
        return signed.url

    def upload_url(self, key: str, *, content_type: str | None = None,
                   size: int | None = None,
                   seconds: int = UPLOAD_URL_SECONDS) -> UploadTarget | None:
        try:
            signed = self._bucket.signed_upload_url(
                key, expires_in=seconds, content_type=content_type, size=size)
        except Exception as error:
            raise StorageError(f"Could not sign an upload link for {key!r}") from error
        # The provider's headers travel with the target. They are signed, so the
        # browser must send them exactly.
        return UploadTarget(url=signed.url, headers=dict(signed.headers), key=key,
                            expires_at=getattr(signed, "expires_at", None))


def build_storage(backend: str | None = None, root: str | None = None) -> Storage:
    """The store named by configuration. Separate from the cache so tests can call it."""
    chosen = (backend or settings.STORAGE_BACKEND).strip().lower()
    if chosen == "local":
        return LocalStorage(root or settings.STORAGE_LOCAL_ROOT)
    if chosen in ("upstash_blob", "blob", "upstash"):
        return BlobStorage()
    raise StorageError(
        f"Unknown STORAGE_BACKEND {chosen!r}. Use 'local' or 'upstash_blob'.")


@lru_cache(maxsize=1)
def get_storage() -> Storage:
    """The process-wide store. One client, reused, as the SDK intends."""
    return build_storage()
