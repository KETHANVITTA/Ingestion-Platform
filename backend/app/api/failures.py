import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_or_404, paginate
from app.api.jobs import jobs_out
from app.db import get_db
from app.failures import JOB_LEVEL_STAGES
from app.job_service import create_reprocess_job
from app.models import Failure, FailureStatus, Job, JobStatus, RejectedRecord, RejectedStatus
from app.schemas import (
    ActionResult,
    DeadLetter,
    FailureOut,
    IdList,
    Page,
    RejectedOut,
    RejectedPatch,
)
from app.tasks.dispatch import enqueue_failure_retry, enqueue_job

router = APIRouter(prefix="/api", tags=["failures"])


# ----------------------------------------------------------------------- failures
@router.get(
    "/failures",
    response_model=Page[FailureOut],
    summary="Processing failures (job, record reference, stage, error, time)",
)
def list_failures(
    job_id: uuid.UUID | None = None,
    status: str | None = Query(None, description="open | resolved | dead (comma separated)"),
    stage: str | None = None,
    page: int = Query(1, ge=1),
    size: int = Query(25, ge=1, le=200),
    db: Session = Depends(get_db),
):
    q = select(Failure).order_by(Failure.created_at.desc())
    if job_id:
        q = q.where(Failure.job_id == job_id)
    if status:
        q = q.where(Failure.status.in_(status.split(",")))
    if stage:
        q = q.where(Failure.stage == stage)
    rows, total = paginate(db, q, page, size)
    return Page(items=[FailureOut.model_validate(r) for r in rows], total=total, page=page, size=size)


@router.post("/failures/retry", response_model=ActionResult, status_code=202, summary="Manually retry failures now")
def retry_failures_now(body: IdList, db: Session = Depends(get_db)):
    q = select(Failure.id).where(Failure.status != FailureStatus.RESOLVED.value)
    if body.ids:
        q = q.where(Failure.id.in_(body.ids))
    elif body.job_id:
        q = q.where(Failure.job_id == body.job_id)
    else:
        raise HTTPException(422, "provide ids or job_id")
    ids = [str(i) for i in db.scalars(q).all()]
    if ids:
        enqueue_failure_retry(ids, manual=True)
    return ActionResult(message=f"retrying {len(ids)} failures", count=len(ids))


# ----------------------------------------------------------------------- dead letter
@router.get("/dead-letter", response_model=DeadLetter, summary="Jobs and failures that exhausted their retries")
def dead_letter(limit: int = Query(100, ge=1, le=500), db: Session = Depends(get_db)):
    jobs = db.scalars(
        select(Job).where(Job.status == JobStatus.DEAD.value).order_by(Job.finished_at.desc()).limit(limit)
    ).all()
    fails = db.scalars(
        select(Failure).where(Failure.status == FailureStatus.DEAD.value, Failure.stage.not_in(JOB_LEVEL_STAGES))
        .order_by(Failure.updated_at.desc()).limit(limit)
    ).all()  # fmt: skip
    tj = db.scalar(select(func.count()).select_from(Job).where(Job.status == JobStatus.DEAD.value)) or 0
    tf = db.scalar(
        select(func.count()).select_from(Failure).where(
            Failure.status == FailureStatus.DEAD.value, Failure.stage.not_in(JOB_LEVEL_STAGES)
        )
    ) or 0  # fmt: skip
    return DeadLetter(
        jobs=jobs_out(db, list(jobs)),
        failures=[FailureOut.model_validate(f) for f in fails],
        total_jobs=tj,
        total_failures=tf,
    )


# ----------------------------------------------------------------------- rejected records
@router.get("/rejected", response_model=Page[RejectedOut], summary="Records that failed validation, with their errors")
def list_rejected(
    job_id: uuid.UUID | None = None,
    source_id: uuid.UUID | None = None,
    status: str | None = Query("pending", description="pending | reprocessed | discarded (comma separated)"),
    page: int = Query(1, ge=1),
    size: int = Query(25, ge=1, le=200),
    db: Session = Depends(get_db),
):
    q = select(RejectedRecord).order_by(RejectedRecord.created_at.desc(), RejectedRecord.row_number)
    if job_id:
        q = q.where(RejectedRecord.job_id == job_id)
    if source_id:
        q = q.where(RejectedRecord.source_id == source_id)
    if status:
        q = q.where(RejectedRecord.status.in_(status.split(",")))
    rows, total = paginate(db, q, page, size)
    return Page(items=[RejectedOut.model_validate(r) for r in rows], total=total, page=page, size=size)


@router.patch(
    "/rejected/{rejected_id}",
    response_model=RejectedOut,
    summary="Correct a rejected record's data before reprocessing",
)
def edit_rejected(rejected_id: uuid.UUID, body: RejectedPatch, db: Session = Depends(get_db)):
    rec = get_or_404(db, RejectedRecord, rejected_id, "rejected record")
    if rec.status == RejectedStatus.REPROCESSED.value:
        raise HTTPException(409, "record was already reprocessed")
    rec.raw = body.raw
    rec.status = RejectedStatus.PENDING.value
    db.commit()
    return RejectedOut.model_validate(rec)


@router.post(
    "/rejected/reprocess",
    response_model=ActionResult,
    status_code=202,
    summary="Re-run rejected records through the pipeline",
)
def reprocess_rejected(body: IdList, db: Session = Depends(get_db)):
    q = select(RejectedRecord).where(RejectedRecord.status == RejectedStatus.PENDING.value)
    if body.ids:
        q = q.where(RejectedRecord.id.in_(body.ids))
    elif body.job_id:
        q = q.where(RejectedRecord.job_id == body.job_id)
    else:
        raise HTTPException(422, "provide ids or job_id")
    recs = db.scalars(q.order_by(RejectedRecord.created_at, RejectedRecord.row_number)).all()
    if not recs:
        return ActionResult(message="nothing to reprocess", count=0)
    by_source: dict[uuid.UUID, list[RejectedRecord]] = {}
    for r in recs:
        by_source.setdefault(r.source_id, []).append(r)
    jobs = []
    for source_id, group in by_source.items():  # a job runs against exactly one source's mapping rules
        job = create_reprocess_job(db, source_id, [str(r.id) for r in group])
        for r in group:
            r.reprocess_job_id = job.id
        jobs.append(job)
    db.commit()
    for j in jobs:
        enqueue_job(j.id)
    return ActionResult(message=f"reprocessing {len(recs)} records", job_ids=[j.id for j in jobs], count=len(recs))


@router.post("/rejected/discard", response_model=ActionResult, summary="Mark rejected records as discarded")
def discard_rejected(body: IdList, db: Session = Depends(get_db)):
    if not body.ids:
        raise HTTPException(422, "provide ids")
    recs = db.scalars(
        select(RejectedRecord).where(RejectedRecord.id.in_(body.ids), RejectedRecord.status == "pending")
    ).all()
    for r in recs:
        r.status = RejectedStatus.DISCARDED.value
    db.commit()
    return ActionResult(message=f"discarded {len(recs)} records", count=len(recs))
