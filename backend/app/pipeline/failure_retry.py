"""Retry individual failures (automatic with backoff, or manual from the UI/API)."""

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.failures import JOB_LEVEL_STAGES
from app.logging_config import get_logger
from app.models import Failure, FailureStatus, Job, JobStatus, Record, Stage, utcnow
from app.pipeline.processor import ChunkProcessor, Item, SourceRuntime
from app.retry import next_retry_at
from app.search.backend import SearchBackend
from app.search.indexing import index_records

log = get_logger(__name__)


def retry_failures(session: Session, failure_ids: list[str], backend: SearchBackend, manual: bool) -> dict[str, int]:
    """Retry each failure once. Returns counts. Job-level failures are retried by re-queueing the job
    (manual only; automatic job retries are driven by the runner itself)."""
    from app.tasks.dispatch import enqueue_job

    summary = {"resolved": 0, "still_failing": 0, "dead": 0, "requeued_jobs": 0, "skipped": 0}
    ids = [uuid.UUID(i) for i in failure_ids]
    failures = session.scalars(
        select(Failure).where(Failure.id.in_(ids)).order_by(Failure.created_at).with_for_update(skip_locked=True)
    ).all()
    requeue: list[uuid.UUID] = []
    to_index: list[tuple[Failure, list[Record]]] = []

    for f in failures:
        if f.status == FailureStatus.RESOLVED.value:
            summary["skipped"] += 1
            continue
        if not manual and (
            f.status != FailureStatus.OPEN.value or f.next_retry_at is None or f.next_retry_at > utcnow()
        ):
            summary["skipped"] += 1  # duplicate delivery / not due yet
            continue
        if f.stage in JOB_LEVEL_STAGES:
            if manual and _requeue_job(session, f.job_id):
                requeue.append(f.job_id)
                summary["requeued_jobs"] += 1
            else:
                summary["skipped"] += 1
            continue
        f.attempts += 1
        try:
            if f.stage == Stage.INDEX.value:
                to_index.append((f, _records_for(session, f)))
                continue
            outcome = _replay_pipeline(session, f)
            _resolve(session, f, outcome)
            summary["resolved"] += 1
        except Exception as exc:  # noqa: BLE001
            _mark_failed_again(f, exc)
            summary["dead" if f.status == FailureStatus.DEAD.value else "still_failing"] += 1
    session.commit()

    # index-stage retries share one bulk request
    for f, records in to_index:
        try:
            errors = index_records(session, records, backend)
            if errors:
                raise RuntimeError("; ".join(sorted(set(errors.values())))[:500])
            f.status, f.resolved_at = FailureStatus.RESOLVED.value, utcnow()
            summary["resolved"] += 1
        except Exception as exc:  # noqa: BLE001
            session.rollback()
            session.add(f)
            _mark_failed_again(f, exc)
            summary["dead" if f.status == FailureStatus.DEAD.value else "still_failing"] += 1
        session.commit()
    for job_id in requeue:
        enqueue_job(job_id)
    return summary


def _records_for(session: Session, f: Failure) -> list[Record]:
    ids = [uuid.UUID(x) for x in (f.payload or {}).get("record_ids", [])] if f.payload else []
    if f.record_id:
        ids.append(f.record_id)
    return list(session.scalars(select(Record).where(Record.id.in_(ids))))


def _replay_pipeline(session: Session, f: Failure) -> str:
    """Re-run map -> validate -> dedupe -> persist for the stored raw record. Raises on failure."""
    payload: dict[str, Any] = f.payload or {}
    if "raw" not in payload:
        raise ValueError("failure has no stored payload to replay")
    job = session.get(Job, f.job_id)
    rt = SourceRuntime.load(session, job.source_id)
    rej_id = payload.get("rejected_id")
    item = Item(payload.get("row", 0), payload["raw"], uuid.UUID(rej_id) if rej_id else None)
    res = ChunkProcessor(session, rt, job).process_chunk([item], on_error="raise")
    st = res.stats
    # the record was counted as failed by the original run: move it to its real outcome
    job.failed_count = max(0, job.failed_count - 1)
    for name in ("created", "updated", "skipped", "rejected"):
        if getattr(st, name):
            setattr(job, f"{name}_count", getattr(job, f"{name}_count") + 1)
    if res.touched:
        session.flush()
        try:
            errors = index_records(session, res.touched, _backend())
            if errors:
                log.warning("index error after replay", errors=errors)
        except Exception:  # noqa: BLE001 - stays `pending`; sweeper will index it
            log.warning("index unavailable after replay")
    return "rejected" if st.rejected else "ok"


def _backend() -> SearchBackend:
    from app.search.backend import get_backend

    return get_backend()


def _resolve(session: Session, f: Failure, outcome: str) -> None:
    f.status, f.resolved_at, f.next_retry_at = FailureStatus.RESOLVED.value, utcnow(), None
    if outcome == "rejected":
        f.message = f"{f.message} | replay: record is invalid and was moved to rejected records"


def _mark_failed_again(f: Failure, exc: Exception) -> None:
    f.message = f"{type(exc).__name__}: {exc}"[:2000]
    if f.attempts >= f.max_attempts:
        f.status, f.next_retry_at = FailureStatus.DEAD.value, None
    else:
        f.status, f.next_retry_at = FailureStatus.OPEN.value, next_retry_at(f.attempts + 1)


def _requeue_job(session: Session, job_id: uuid.UUID) -> bool:
    job = session.get(Job, job_id, with_for_update=True)
    if job is None or job.status not in (JobStatus.DEAD.value, JobStatus.RETRY_SCHEDULED.value):
        return False
    job.status, job.attempt, job.next_retry_at, job.finished_at = JobStatus.QUEUED.value, 0, None, None
    job.queued_at = utcnow()
    return True
