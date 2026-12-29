"""Periodic housekeeping, called by the scheduler service on every tick. Each function is
idempotent and safe to run from several scheduler replicas (row locks with SKIP LOCKED)."""

import uuid
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.failures import JOB_LEVEL_STAGES
from app.job_service import compute_next_run, create_api_job
from app.logging_config import get_logger
from app.models import (
    ACTIVE_JOB_STATUSES,
    Failure,
    FailureStatus,
    Job,
    JobStatus,
    Record,
    Source,
    utcnow,
)
from app.retry import backoff_seconds

log = get_logger(__name__)


def enqueue_due_sources(session: Session) -> list[Job]:
    """Create a job for every source whose schedule is due (skipping sources that are still running)."""
    now = utcnow()
    due = session.scalars(
        select(Source)
        .where(Source.schedule_enabled.is_(True), Source.next_run_at <= now, Source.api_config.is_not(None))
        .with_for_update(skip_locked=True)
    ).all()
    jobs: list[Job] = []
    for src in due:
        busy = session.scalar(
            select(func.count())
            .select_from(Job)
            .where(Job.source_id == src.id, Job.status.in_([s.value for s in ACTIVE_JOB_STATUSES]))
        )
        if not busy:
            job = create_api_job(session, src, triggered_by="schedule")
            jobs.append(job)
            log.info("scheduled run", source=src.name, job_id=str(job.id))
        src.next_run_at = compute_next_run(src, now)  # skipped runs are not queued up
    session.commit()
    return jobs


def reap_stale_jobs(session: Session) -> list[Job]:
    """Handle jobs whose worker died: stale `running` -> retry/dead; long-unclaimed `queued` -> re-enqueue."""
    s = get_settings()
    now = utcnow()
    to_enqueue: list[Job] = []

    stale = session.scalars(
        select(Job)
        .where(
            Job.status == JobStatus.RUNNING.value, Job.heartbeat_at < now - timedelta(seconds=s.job_stale_after_seconds)
        )
        .with_for_update(skip_locked=True)
    ).all()
    for job in stale:
        job.last_error = "worker stopped sending heartbeats"
        if job.attempt < job.max_retries:
            job.attempt += 1
            delay = backoff_seconds(job.attempt, s)
            job.status, job.next_retry_at = JobStatus.RETRY_SCHEDULED.value, now + timedelta(seconds=delay)
            to_enqueue.append(job)
        else:
            job.status, job.finished_at = JobStatus.DEAD.value, now
        log.warning("reaped stale job", job_id=str(job.id), status=job.status)

    lost = session.scalars(
        select(Job)
        .where(
            Job.status.in_([JobStatus.QUEUED.value, JobStatus.RETRY_SCHEDULED.value]),
            func.coalesce(Job.next_retry_at, Job.queued_at) < now - timedelta(seconds=s.job_requeue_after_seconds),
        )
        .with_for_update(skip_locked=True)
    ).all()
    for job in lost:
        job.queued_at = now  # claim_job() makes duplicate deliveries harmless
        job.next_retry_at = None
        to_enqueue.append(job)
    session.commit()
    return to_enqueue


def due_failure_ids(session: Session, limit: int = 200) -> list[str]:
    """Record-level failures whose backoff has elapsed."""
    ids = session.scalars(
        select(Failure.id)
        .where(
            Failure.status == FailureStatus.OPEN.value,
            Failure.next_retry_at <= utcnow(),
            Failure.attempts < Failure.max_attempts,
            Failure.stage.not_in(JOB_LEVEL_STAGES),
        )
        .order_by(Failure.next_retry_at)
        .limit(limit)
    ).all()
    return [str(i) for i in ids]


def has_pending_index(session: Session) -> bool:
    s = get_settings()
    cutoff = utcnow() - timedelta(seconds=s.index_pending_after_seconds)
    return bool(
        session.scalar(
            select(func.count()).select_from(
                select(Record.id).where(Record.index_state == "pending", Record.updated_at < cutoff).limit(1).subquery()
            )
        )
    )


def reconcile_index_failures(session: Session, limit: int = 500) -> int:
    """Resolve index-stage failures whose records have since been indexed (by a retry or by the
    pending-index sweeper after the search cluster recovered), so the dead-letter view stays honest."""
    fails = session.scalars(
        select(Failure)
        .where(Failure.stage == "index", Failure.status.in_([FailureStatus.OPEN.value, FailureStatus.DEAD.value]))
        .order_by(Failure.created_at)
        .limit(limit)
    ).all()
    resolved = 0
    for f in fails:
        ids = [uuid.UUID(x) for x in (f.payload or {}).get("record_ids", [])]
        if f.record_id:
            ids.append(f.record_id)
        if not ids:
            continue
        not_indexed = session.scalar(
            select(func.count()).select_from(Record).where(Record.id.in_(ids), Record.index_state != "indexed")
        )
        if not_indexed == 0:
            f.status, f.resolved_at, f.next_retry_at = FailureStatus.RESOLVED.value, utcnow(), None
            resolved += 1
    session.commit()
    return resolved
