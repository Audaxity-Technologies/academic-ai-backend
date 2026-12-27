"""Where a submitted lecture goes to be turned into notes.

Turning an hour of audio into notes takes minutes of CPU: transcription, then
several model calls, then a PDF. Until now that ran as a FastAPI background task
— in the API process itself. For one teacher on a laptop that is fine. For two
hundred teachers finishing afternoon classes within the same ten minutes it is
not: the work competes with every page request, and the measurements in
`docs/SCALE_AND_CLOUD.md` show one process saturating at about 25 requests a
second before any of this lands on it.

So there are two modes, chosen by whether `REDIS_URL` is set.

**Without it**, nothing changes: `BackgroundTasks` runs the work in the API
process after the response is sent. One process, no extra moving parts, and a
restart mid-lecture is recovered by `reclaim_if_orphaned`.

**With it**, the API only enqueues, and `scripts/worker.py` does the work in its
own process — which can be a different machine, sized for CPU, scaled by running
more of them, and restarted without touching the website.

The queued function is the same one the background task called, so the two modes
cannot drift apart: there is one implementation of "make the notes", and this
module only decides where it runs.
"""
from __future__ import annotations

import logging
from uuid import UUID

from fastapi import BackgroundTasks

from app.core import shared_state

logger = logging.getLogger(__name__)

QUEUE_NAME = "lectures"

# An hour's lecture takes about 100 seconds. The ceiling is generous because the
# cost of cutting a real run short is a lost class, while the cost of a stuck job
# sitting for an hour is a teacher waiting — and `reclaim_if_orphaned` already
# rescues a lecture whose worker died.
JOB_TIMEOUT_SECONDS = 60 * 60
# Finished jobs are kept briefly so a failure can be read in `rq info` while
# someone is still looking at it; the lecture's own row is the lasting record.
RESULT_TTL_SECONDS = 24 * 60 * 60


def lecture_queue():
    """The RQ queue, or None when this deployment runs work in-process.

    LECTURE_JOBS=in_process keeps the work here even when Redis is configured for
    the shared limits: the hosted setup whose heavy steps are cloud calls, and which
    has no worker reading the queue. Queuing there would leave lectures waiting for
    a machine that does not exist.
    """
    from app.core.config import settings

    if settings.LECTURE_JOBS == "in_process":
        return None
    client = shared_state.redis_client()
    if client is None:
        return None
    from rq import Queue  # only needed where a queue is configured

    return Queue(QUEUE_NAME, connection=client)


def enqueue_lecture(
    background_tasks: BackgroundTasks,
    lecture_id: UUID,
    claim_key: tuple[str, str] | None,
) -> str:
    """Arrange for this lecture's notes to be made. Returns where it went.

    Never raises: a lecture that cannot be queued still has to be processed, so
    a Redis that has gone away falls back to doing the work here rather than
    losing the submission. The teacher's lecture matters more than the tidiness
    of the architecture.
    """
    queue = None
    try:
        queue = lecture_queue()
    except Exception:
        logger.exception("Could not reach the lecture queue; running in-process")

    if queue is not None:
        try:
            queue.enqueue(
                "app.services.lecture_processing.run_lecture_processing",
                lecture_id,
                claim_key,
                job_timeout=JOB_TIMEOUT_SECONDS,
                result_ttl=RESULT_TTL_SECONDS,
            )
            return "queue"
        except Exception:
            logger.exception("Enqueueing lecture %s failed; running in-process",
                             lecture_id)

    from app.services.lecture_processing import run_lecture_processing

    background_tasks.add_task(run_lecture_processing, lecture_id, claim_key)
    return "in-process"
