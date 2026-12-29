"""Creating and controlling jobs (shared by the API and the scheduler)."""

import uuid
from datetime import datetime, timedelta

from croniter import croniter
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Job, JobKind, JobStatus, Source, utcnow


def create_file_job(
    session: Session, source: Source, path: str, filename: str, fmt: str, size: int, chunk_size: int | None
) -> Job:
    s = get_settings()
    job = Job(
        id=uuid.uuid4(), source_id=source.id, kind=JobKind.FILE_INGEST.value, triggered_by="upload",
        file_path=path, original_filename=filename, file_format=fmt, file_size=size,
        chunk_size=chunk_size or s.default_chunk_size, max_retries=s.job_max_retries,
    )  # fmt: skip
    session.add(job)
    return job


def create_api_job(session: Session, source: Source, triggered_by: str = "manual") -> Job:
    s = get_settings()
    if not source.api_config:
        raise ValueError("source has no API configuration")
    job = Job(
        id=uuid.uuid4(), source_id=source.id, kind=JobKind.API_INGEST.value, triggered_by=triggered_by,
        chunk_size=s.default_chunk_size, max_retries=s.job_max_retries,
    )  # fmt: skip
    session.add(job)
    return job


def create_reprocess_job(session: Session, source_id: uuid.UUID, rejected_ids: list[str]) -> Job:
    s = get_settings()
    job = Job(
        id=uuid.uuid4(), source_id=source_id, kind=JobKind.REPROCESS_REJECTED.value, triggered_by="manual",
        params={"rejected_ids": rejected_ids}, chunk_size=s.default_chunk_size, max_retries=s.job_max_retries,
    )  # fmt: skip
    session.add(job)
    return job


def compute_next_run(source: Source, after: datetime | None = None) -> datetime | None:
    after = after or utcnow()
    if not source.schedule_enabled:
        return None
    if source.schedule_cron:
        return croniter(source.schedule_cron, after).get_next(datetime)
    if source.schedule_interval_seconds:
        return after + timedelta(seconds=source.schedule_interval_seconds)
    return None


def requeue_job_manually(job: Job) -> None:
    """Manual retry of a dead / retry_scheduled / cancelled job: resumes from its checkpoint."""
    if job.status not in (JobStatus.DEAD.value, JobStatus.RETRY_SCHEDULED.value, JobStatus.CANCELLED.value):
        raise ValueError(f"job is {job.status}; only dead, retry_scheduled or cancelled jobs can be retried")
    job.status, job.attempt, job.next_retry_at, job.finished_at = JobStatus.QUEUED.value, 0, None, None
    job.cancel_requested = False
    job.queued_at = utcnow()
