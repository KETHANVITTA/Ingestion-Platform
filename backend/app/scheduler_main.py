"""Scheduler entrypoint: `python -m app.scheduler_main`.

Each tick: (1) start due scheduled API ingestions, (2) reap jobs whose worker died,
(3) auto-retry failures whose backoff elapsed, (4) sweep records not yet indexed and close index failures
whose records are now indexed.
"""

import signal
import time

from app.config import get_settings
from app.db import session_scope
from app.health_server import start_health_server
from app.logging_config import configure_logging, get_logger
from app.scheduling import (
    due_failure_ids,
    enqueue_due_sources,
    has_pending_index,
    reap_stale_jobs,
    reconcile_index_failures,
)
from app.tasks.dispatch import enqueue_failure_retry, enqueue_job, enqueue_reindex_pending

log = get_logger("scheduler")
_running = True
_last_tick = 0.0


def tick() -> None:
    global _last_tick
    with session_scope() as s:
        for job in enqueue_due_sources(s):
            enqueue_job(job.id)
    with session_scope() as s:
        for job in reap_stale_jobs(s):
            enqueue_job(job.id)
    with session_scope() as s:
        ids = due_failure_ids(s)
    if ids:
        enqueue_failure_retry(ids, manual=False)
    with session_scope() as s:
        pending = has_pending_index(s)
    if pending:
        enqueue_reindex_pending()
    else:
        with session_scope() as s:
            reconcile_index_failures(s)
    _last_tick = time.time()


def main() -> None:
    global _running
    configure_logging()
    settings = get_settings()
    start_health_server("scheduler", extra=lambda: {"last_tick_age_s": round(time.time() - _last_tick, 1)})
    signal.signal(signal.SIGTERM, lambda *_: globals().update(_running=False))
    log.info("scheduler started", tick_seconds=settings.scheduler_tick_seconds)
    while _running:
        try:
            tick()
        except Exception as exc:  # noqa: BLE001 - never die because Redis/DB blinked
            log.error("scheduler tick failed", error=str(exc))
        time.sleep(settings.scheduler_tick_seconds)


if __name__ == "__main__":
    main()
