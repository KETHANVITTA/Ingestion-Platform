import math
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_or_404, paginate
from app.db import get_db
from app.failures import JOB_LEVEL_STAGES
from app.job_service import requeue_job_manually
from app.models import AuditEvent, Failure, FailureStatus, Job, JobStatus, Source, utcnow
from app.schemas import ActionResult, JobOut, Page
from app.tasks.dispatch import enqueue_failure_retry, enqueue_job

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


def job_out(job: Job, source_name: str | None = None, open_failures: int = 0) -> JobOut:
    out = JobOut.model_validate(job)
    out.source_name = source_name
    out.open_failures = open_failures
    if job.total_records:
        out.chunks_total = math.ceil(job.total_records / job.chunk_size)
        out.progress = (
            100.0
            if job.status == JobStatus.COMPLETED.value
            else round(min(100.0, job.processed_count / job.total_records * 100), 1)
        )
    elif job.status == JobStatus.COMPLETED.value:
        out.progress = 100.0
    return out


def jobs_out(db: Session, jobs: list[Job]) -> list[JobOut]:
    if not jobs:
        return []
    ids = [j.id for j in jobs]
    names = dict(db.execute(select(Source.id, Source.name).where(Source.id.in_({j.source_id for j in jobs}))).all())
    fails = dict(
        db.execute(
            select(Failure.job_id, func.count())
            .where(Failure.job_id.in_(ids), Failure.status.in_([FailureStatus.OPEN.value, FailureStatus.DEAD.value]),
                   Failure.stage.not_in(JOB_LEVEL_STAGES))
            .group_by(Failure.job_id)
        ).all()
    )  # fmt: skip
    return [job_out(j, names.get(j.source_id), fails.get(j.id, 0)) for j in jobs]


@router.get("", response_model=Page[JobOut], summary="List jobs (newest first)")
def list_jobs(
    status: str | None = None,
    source_id: uuid.UUID | None = None,
    page: int = Query(1, ge=1),
    size: int = Query(25, ge=1, le=100),
    db: Session = Depends(get_db),
):
    q = select(Job).order_by(Job.created_at.desc())
    if status:
        q = q.where(Job.status.in_(status.split(",")))
    if source_id:
        q = q.where(Job.source_id == source_id)
    rows, total = paginate(db, q, page, size)
    return Page(items=jobs_out(db, rows), total=total, page=page, size=size)


@router.get("/{job_id}", response_model=JobOut, summary="Job details and live progress")
def get_job(job_id: uuid.UUID, db: Session = Depends(get_db)):
    job = get_or_404(db, Job, job_id, "job")
    return jobs_out(db, [job])[0]


@router.post(
    "/{job_id}/retry",
    response_model=JobOut,
    status_code=202,
    summary="Manually retry a dead / retrying / cancelled job",
)
def retry_job(job_id: uuid.UUID, db: Session = Depends(get_db)):
    job = db.get(Job, job_id, with_for_update=True)
    if job is None:
        raise HTTPException(404, "job not found")
    try:
        requeue_job_manually(job)
    except ValueError as e:
        raise HTTPException(409, str(e)) from None
    db.commit()
    enqueue_job(job.id)
    return jobs_out(db, [job])[0]


@router.post("/{job_id}/cancel", response_model=JobOut, summary="Cancel a queued or running job")
def cancel_job(job_id: uuid.UUID, db: Session = Depends(get_db)):
    job = db.get(Job, job_id, with_for_update=True)
    if job is None:
        raise HTTPException(404, "job not found")
    if job.status == JobStatus.RUNNING.value:
        job.cancel_requested = True  # honoured at the next chunk boundary
    elif job.status in (JobStatus.QUEUED.value, JobStatus.RETRY_SCHEDULED.value):
        job.status, job.finished_at = JobStatus.CANCELLED.value, utcnow()
    else:
        raise HTTPException(409, f"job is {job.status} and cannot be cancelled")
    db.commit()
    return jobs_out(db, [job])[0]


@router.post(
    "/{job_id}/retry-failures",
    response_model=ActionResult,
    status_code=202,
    summary="Retry every failed record of a job",
)
def retry_job_failures(job_id: uuid.UUID, db: Session = Depends(get_db)):
    get_or_404(db, Job, job_id, "job")
    ids = db.scalars(
        select(Failure.id).where(
            Failure.job_id == job_id,
            Failure.status.in_([FailureStatus.OPEN.value, FailureStatus.DEAD.value]),
            Failure.stage.not_in(JOB_LEVEL_STAGES),
        )
    ).all()
    if ids:
        enqueue_failure_retry([str(i) for i in ids], manual=True)
    return ActionResult(message=f"retrying {len(ids)} failed records", count=len(ids))


@router.get("/{job_id}/audit", summary="Per-record outcomes of a job (created / merged / skipped ...)")
def job_audit(
    job_id: uuid.UUID, action: str | None = None, page: int = Query(1, ge=1), size: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
):  # fmt: skip
    get_or_404(db, Job, job_id, "job")
    q = select(AuditEvent).where(AuditEvent.job_id == job_id).order_by(AuditEvent.id)
    if action:
        q = q.where(AuditEvent.action == action)
    rows, total = paginate(db, q, page, size)
    items = [
        {
            "id": e.id,
            "record_id": str(e.record_id),
            "action": e.action,
            "details": e.details,
            "created_at": e.created_at,
        }
        for e in rows
    ]
    return {"items": items, "total": total, "page": page, "size": size}
