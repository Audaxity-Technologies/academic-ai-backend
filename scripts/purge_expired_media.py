"""Delete recordings and working folders past their retention window.

Run it on a schedule — nightly is the usual choice — on the machine that holds
the files:

    python scripts/purge_expired_media.py --dry-run     # show what would go
    python scripts/purge_expired_media.py               # do it

The windows are `RETENTION_RECORDING_DAYS` and `RETENTION_DEBUG_DAYS`
(both 90 days by default); set either to 0 to keep that kind of file forever.

`--dry-run` is not decoration. The first run of this on a real installation is
deleting the only copy of hundreds of lectures' audio, and seeing the count and
the megabytes first is how you find out that someone set the window to 9 instead
of 90.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import settings  # noqa: E402
from app.database.session import SessionLocal  # noqa: E402
from app.services.retention import purge_expired_media  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true",
                        help="report what would be removed, and remove nothing")
    args = parser.parse_args()

    print(f"Recordings kept for {settings.RETENTION_RECORDING_DAYS} day(s); "
          f"working folders for {settings.RETENTION_DEBUG_DAYS} day(s).")
    if not settings.RETENTION_RECORDING_DAYS and not settings.RETENTION_DEBUG_DAYS:
        print("Both windows are 0, so nothing is ever purged. Nothing to do.")
        return 0

    db = SessionLocal()
    try:
        report = purge_expired_media(db, dry_run=args.dry_run)
        # Product analytics past their retention window go with the media.
        events_removed = 0
        if not args.dry_run:
            from app.services.product_analytics import purge_old_events
            events_removed = purge_old_events(db)
    finally:
        db.close()

    print(("Would remove: " if args.dry_run else "Removed: ") + report.summary())
    if events_removed:
        print(f"Old product events removed: {events_removed}")
    if report.lectures_touched:
        print(f"Lectures affected: {len(report.lectures_touched)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
