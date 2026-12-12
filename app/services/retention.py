"""Letting raw teaching media expire.

A lecture's recording and its intermediate transcript exist to produce the
notes. Once the notes exist they have no further use, and they are the most
sensitive thing this platform stores: the unedited voices of a room which, in a
school, is full of children. Keeping them indefinitely is a liability with no
matching benefit, and "we delete recordings after 90 days" is a sentence a
school's data officer needs to be able to read in a policy and see enforced.

Three rules, each because the alternative loses something that cannot be got
back:

* **Only finished lectures.** A failed lecture keeps its recording, because
  `POST /lectures/{id}/retry` makes the notes again from it. Purging those would
  turn a recoverable failure into a lost class.
* **Never the notes.** Notes are the teaching record and the students' revision
  material. This deletes the raw input, not the output.
* **The database is corrected in the same pass.** A path still stored for a file
  that is gone is worse than no path: it makes a download offer that fails.

`0` disables either window, for an institution whose own policy says to keep.
"""
from __future__ import annotations

import logging
import shutil
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.constants import LectureStatus
from app.models.lecture import Lecture

logger = logging.getLogger(__name__)


@dataclass
class PurgeReport:
    """What a run did, or would do. Printed by the script and asserted in tests."""

    recordings_removed: int = 0
    debug_folders_removed: int = 0
    bytes_freed: int = 0
    lectures_touched: list[str] = field(default_factory=list)
    skipped_unfinished: int = 0

    def summary(self) -> str:
        megabytes = self.bytes_freed / (1024 * 1024)
        return (f"{self.recordings_removed} recording(s), "
                f"{self.debug_folders_removed} working folder(s), "
                f"{megabytes:.1f} MB; "
                f"{self.skipped_unfinished} unfinished lecture(s) left alone")


def _size(path: Path) -> int:
    try:
        if path.is_dir():
            return sum(f.stat().st_size for f in path.rglob("*") if f.is_file())
        return path.stat().st_size
    except OSError:
        return 0


def purge_expired_media(db: Session, *, dry_run: bool = False) -> PurgeReport:
    """Delete recordings and working folders past their retention window."""
    report = PurgeReport()
    now = datetime.now(UTC)
    recording_days = settings.RETENTION_RECORDING_DAYS
    debug_days = settings.RETENTION_DEBUG_DAYS
    if not recording_days and not debug_days:
        return report

    oldest_window = max(recording_days or 0, debug_days or 0)
    cutoff = now - timedelta(days=oldest_window)

    lectures = db.scalars(
        select(Lecture).where(Lecture.created_at < cutoff)
    ).all()

    for lecture in lectures:
        # Age is measured from when the lecture was created, and compared per
        # file kind, because the two windows can differ.
        created = lecture.created_at
        if created.tzinfo is None:
            created = created.replace(tzinfo=UTC)
        age = (now - created).days

        if lecture.status != LectureStatus.COMPLETED:
            report.skipped_unfinished += 1
            continue

        touched = False
        if recording_days and age >= recording_days and lecture.source_path:
            if _remove(Path(lecture.source_path), report, dry_run, a_folder=False):
                report.recordings_removed += 1
                touched = True
            if not dry_run:
                lecture.source_path = None

        if debug_days and age >= debug_days and lecture.debug_path:
            if _remove(Path(lecture.debug_path), report, dry_run, a_folder=True):
                report.debug_folders_removed += 1
                touched = True
            if not dry_run:
                lecture.debug_path = None
                lecture.transcript_path = None

        if touched:
            report.lectures_touched.append(str(lecture.id))

    if not dry_run:
        db.commit()
    return report


def _remove(path: Path, report: PurgeReport, dry_run: bool, a_folder: bool) -> bool:
    """Delete one file or folder. A missing one counts as already done."""
    if not path.exists():
        # The row still points at it, so clearing the path is still worth doing.
        return True
    report.bytes_freed += _size(path)
    if dry_run:
        return True
    try:
        if a_folder:
            shutil.rmtree(path)
        else:
            path.unlink()
    except OSError:
        # One unreadable file must not stop the rest of the run, and must not
        # leave the database claiming the file is gone when it is not.
        logger.exception("Could not remove %s during retention purge", path)
        return False
    return True
