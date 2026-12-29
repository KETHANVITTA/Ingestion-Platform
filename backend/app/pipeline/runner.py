"""Executes one job: claim -> stream input in chunks -> process -> checkpoint -> index.

Failure handling
----------------
* A bad *record* never fails the job: it becomes a rejected record (data problem) or a Failure
  row (processing problem) and the chunk carries on.
* An unexpected *job-level* exception rolls back the current chunk, then the job is rescheduled
  with exponential backoff (resuming from the last committed checkpoint) until `max_retries` is
  exhausted, after which it is `dead` (dead-letter view).
* Errors that retrying cannot fix (`PermanentJobError`) go straight to `dead`.
"""

import itertools
import threading
import uuid
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.connectors.rest import ApiConfig, ApiFetchError, iter_api_records
from app.db import new_session, session_scope
from app.failures import JOB_LEVEL_STAGES, make_failure
from app.logging_config import get_logger
from app.models import (
    Failure,
    FailureStatus,
    Job,
    JobKind,
    JobStatus,
    RejectedRecord,
    Source,
    Stage,
    utcnow,
)
from app.pipeline.processor import ChunkProcessor, ChunkResult, Item, SourceRuntime
from app.pipeline.readers import chunked, count_records, iter_records
from app.retry import backoff_seconds
from app.search.backend import SearchBackend, get_backend
from app.search.indexing import index_records

log = get_logger(__name__)


class PermanentJobError(Exception):
    """Retrying cannot help (bad config, missing file, auth failure)."""

    def __init__(self, message: str, stage: Stage = Stage.JOB):
        super().__init__(message)
        self.stage = stage


class JobCancelled(Exception):
    pass


# ---------------------------------------------------------------------------- heartbeat


class Heartbeat:
    """Background thread that proves the worker is alive even while blocked on slow I/O."""

    def __init__(self, job_id: uuid.UUID, interval: float = 15.0):
        self.job_id, self.interval = job_id, interval
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                with session_scope() as s:
                    s.execute(update(Job).where(Job.id == self.job_id).values(heartbeat_at=utcnow()))
            except Exception:  # noqa: BLE001
                log.warning("heartbeat failed", job_id=str(self.job_id))

    def __enter__(self) -> "Heartbeat":
        self._t.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        self._t.join(timeout=5)


# --------------------------------------------------------------------------- claim


def claim_job(job_id: uuid.UUID) -> bool:
    """Atomically move queued/retry_scheduled -> running. Duplicate deliveries lose the race and exit."""
    with session_scope() as s:
        job = s.execute(select(Job).where(Job.id == job_id).with_for_update()).scalar_one_or_none()
        if job is None or job.status not in (JobStatus.QUEUED.value, JobStatus.RETRY_SCHEDULED.value):
            return False
        now = utcnow()
        job.status = JobStatus.RUNNING.value
        job.started_at = job.started_at or now
        job.heartbeat_at = now
        job.next_retry_at = None
        return True


# ----------------------------------------------------------------------------- run


def run_job(job_id: uuid.UUID, backend: SearchBackend | None = None) -> None:
    if not claim_job(job_id):
        log.info("job not claimable, skipping", job_id=str(job_id))
        return
    backend = backend or get_backend()
    session = new_session()
    try:
        with Heartbeat(job_id):
            _execute(session, job_id, backend)
    except JobCancelled:
        session.rollback()
        _finish(job_id, JobStatus.CANCELLED)
        log.info("job cancelled", job_id=str(job_id))
    except Exception as exc:  # noqa: BLE001
        session.rollback()
        log.error("job failed", job_id=str(job_id), error=str(exc), exc_info=True)
        _handle_job_failure(job_id, exc)
    finally:
        session.close()


def _execute(session: Session, job_id: uuid.UUID, backend: SearchBackend) -> None:
    job = session.get(Job, job_id)
    assert job is not None
    rt = _load_runtime(session, job)
    items = _item_iter(session, job)
    if job.total_records is None and job.kind != JobKind.API_INGEST.value:
        job.total_records = _count(session, job)
        session.commit()

    proc = ChunkProcessor(session, rt, job)
    structlog_ctx = {"job_id": str(job.id), "source_id": str(job.source_id)}
    log.info("job started", attempt=job.attempt, resume_from=job.checkpoint, **structlog_ctx)

    for chunk in chunked(items, job.chunk_size):
        session.refresh(job, ["cancel_requested"])
        if job.cancel_requested:
            raise JobCancelled()
        res = proc.process_chunk(chunk)
        _apply(job, res, len(chunk), chunk[-1].row)
        session.commit()  # data + counters + checkpoint are atomic
        _index_chunk(session, job, res, backend)
        log.info("chunk done", chunk=job.chunks_done, processed=job.processed_count, **structlog_ctx)

    _complete(session, job)
    log.info("job completed", **structlog_ctx)


def _load_runtime(session: Session, job: Job) -> SourceRuntime:
    try:
        return SourceRuntime.load(session, job.source_id)
    except LookupError as e:
        raise PermanentJobError(str(e)) from e


def _item_iter(session: Session, job: Job) -> Iterator[Item]:
    skip = job.checkpoint
    if job.kind == JobKind.FILE_INGEST.value:
        path = Path(job.file_path or "")
        if not path.exists():
            raise PermanentJobError(f"uploaded file not found: {path}", Stage.READ)
        for row, raw in iter_records(path, job.file_format or "csv", skip=skip):
            yield Item(row, raw)
    elif job.kind == JobKind.API_INGEST.value:
        src = session.get(Source, job.source_id)
        try:
            cfg = ApiConfig.model_validate(src.api_config or {})
        except ValueError as e:
            raise PermanentJobError(f"invalid API configuration: {e}", Stage.FETCH) from e
        try:
            for row, raw in itertools.islice(enumerate(iter_api_records(cfg), start=1), skip, None):
                yield Item(row, raw)
        except ApiFetchError as e:
            if not e.retryable:
                raise PermanentJobError(str(e), Stage.FETCH) from e
            raise
    elif job.kind == JobKind.REPROCESS_REJECTED.value:
        for i, rid in enumerate(job.params.get("rejected_ids", []), start=1):
            if i <= skip:
                continue
            rej = session.get(RejectedRecord, uuid.UUID(rid))
            if rej is not None:
                yield Item(i, rej.raw, rejected_id=rej.id)
    else:  # pragma: no cover
        raise PermanentJobError(f"unknown job kind {job.kind}")


def _count(session: Session, job: Job) -> int:
    if job.kind == JobKind.FILE_INGEST.value:
        return count_records(job.file_path or "", job.file_format or "csv")
    return len(job.params.get("rejected_ids", []))


def _apply(job: Job, res: ChunkResult, n: int, last_row: int) -> None:
    st = res.stats
    job.processed_count += n
    job.created_count += st.created
    job.updated_count += st.updated
    job.skipped_count += st.skipped
    job.rejected_count += st.rejected
    job.failed_count += st.failed
    job.chunks_done += 1
    job.checkpoint = last_row
    job.heartbeat_at = utcnow()


def _index_chunk(session: Session, job: Job, res: ChunkResult, backend: SearchBackend) -> None:
    """Index after the chunk's data is safely committed. Index trouble never fails the job:
    records stay in Postgres and failures are tracked + retried with backoff."""
    if not res.touched:
        return
    try:
        failed = index_records(session, res.touched, backend)
        for rid, msg in failed.items():
            session.add(make_failure(job, Stage.INDEX, f"record:{rid}", msg, record_id=rid))
        session.commit()
    except Exception as exc:  # noqa: BLE001 - whole bulk request failed (cluster down, timeout...)
        session.rollback()
        log.warning("bulk index failed", job_id=str(job.id), error=str(exc))
        ids = [str(r.id) for r in res.touched]
        session.add(make_failure(job, Stage.INDEX, f"chunk:{job.chunks_done}", exc, payload={"record_ids": ids}))
        session.commit()


def _complete(session: Session, job: Job) -> None:
    job.status = JobStatus.COMPLETED.value
    job.finished_at = utcnow()
    job.last_error = None
    session.execute(
        update(Failure)
        .where(
            Failure.job_id == job.id, Failure.stage.in_(JOB_LEVEL_STAGES), Failure.status == FailureStatus.OPEN.value
        )
        .values(status=FailureStatus.RESOLVED.value, resolved_at=utcnow())
    )
    if job.kind == JobKind.API_INGEST.value:
        session.execute(update(Source).where(Source.id == job.source_id).values(last_run_at=utcnow()))
    session.commit()


def _finish(job_id: uuid.UUID, status: JobStatus) -> None:
    with session_scope() as s:
        s.execute(update(Job).where(Job.id == job_id).values(status=status.value, finished_at=utcnow()))


def _handle_job_failure(job_id: uuid.UUID, exc: Exception) -> None:
    from app.tasks.dispatch import enqueue_job

    settings = get_settings()
    delay: float | None = None
    with session_scope() as s:
        job = s.execute(select(Job).where(Job.id == job_id).with_for_update()).scalar_one()
        stage = exc.stage if isinstance(exc, PermanentJobError) else Stage.JOB
        s.add(make_failure(job, stage, "job", exc, auto_retry=False))
        s.flush()  # autoflush is off: the UPDATE below must see this row
        job.last_error = f"{type(exc).__name__}: {exc}"[:2000]
        permanent = isinstance(exc, PermanentJobError)
        if not permanent and job.attempt < job.max_retries:
            job.attempt += 1
            delay = backoff_seconds(job.attempt, settings)
            job.status = JobStatus.RETRY_SCHEDULED.value
            job.next_retry_at = utcnow() + timedelta(seconds=delay)
            log.info("job retry scheduled", job_id=str(job_id), attempt=job.attempt, delay_s=round(delay, 1))
        else:
            job.status = JobStatus.DEAD.value
            job.finished_at = utcnow()
            s.execute(
                update(Failure)
                .where(Failure.job_id == job_id, Failure.stage.in_(JOB_LEVEL_STAGES), Failure.status == "open")
                .values(status=FailureStatus.DEAD.value)
            )
            log.error("job is dead", job_id=str(job_id), permanent=permanent)
    if delay is not None:
        enqueue_job(job_id, countdown=delay)
