"""Make lecture notes, in a process of its own.

    python scripts/worker.py

Needs `REDIS_URL` set — without it the API does this work itself and there is
nothing for a worker to take. Run one or more of these on a machine sized for
CPU; transcription is the expensive part, and it no longer competes with serving
the website.

Stopping one is safe. RQ finishes the job in hand before it exits, and a worker
killed outright leaves its lecture marked `processing`, which the API reclaims
and reports to the teacher as interrupted rather than losing silently.
"""
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core import shared_state  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.services.job_queue import QUEUE_NAME  # noqa: E402


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s")

    if not settings.REDIS_URL:
        print("REDIS_URL is not set, so lectures are processed inside the API "
              "process and there is no queue to work on. Set REDIS_URL on both "
              "the API and this worker to split them.", file=sys.stderr)
        return 1

    client = shared_state.redis_client()
    from rq import Queue, Worker

    # The host, never the URL: REDIS_URL carries the password, and a worker's log is
    # the least private thing about a laptop deployment — it gets pasted into chats
    # and issues. urlsplit().hostname drops the credentials for us.
    from urllib.parse import urlsplit

    host = urlsplit(settings.REDIS_URL).hostname or "the configured host"
    print(f"Working the '{QUEUE_NAME}' queue at {host}")
    Worker([Queue(QUEUE_NAME, connection=client)], connection=client).work(
        with_scheduler=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
