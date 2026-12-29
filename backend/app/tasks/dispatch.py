"""Thin enqueue helpers so non-task code never imports Celery tasks at module import time."""

import uuid


def enqueue_job(job_id: uuid.UUID | str, countdown: float = 0) -> None:
    from app.tasks.jobs import run_job_task

    run_job_task.apply_async(args=[str(job_id)], countdown=max(0, countdown))


def enqueue_failure_retry(failure_ids: list[str], manual: bool) -> None:
    from app.tasks.jobs import retry_failures_task

    retry_failures_task.apply_async(args=[failure_ids, manual])


def enqueue_reindex_pending() -> None:
    from app.tasks.jobs import reindex_pending_task

    reindex_pending_task.apply_async()
