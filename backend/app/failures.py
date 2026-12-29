from typing import Any

from app.config import get_settings
from app.models import Failure, FailureStatus, Job, Stage
from app.retry import next_retry_at

JOB_LEVEL_STAGES = (Stage.JOB.value, Stage.READ.value, Stage.FETCH.value)  # retried via the job, not per record


def make_failure(
    job: Job, stage: Stage, record_ref: str, exc: BaseException | str, payload: Any = None,
    record_id=None, auto_retry: bool = True,
) -> Failure:  # fmt: skip
    s = get_settings()
    return Failure(
        job_id=job.id,
        source_id=job.source_id,
        record_ref=record_ref,
        record_id=record_id,
        stage=stage.value,
        error_type=type(exc).__name__ if isinstance(exc, BaseException) else "Error",
        message=str(exc)[:2000],
        payload=payload,
        status=FailureStatus.OPEN.value,
        attempts=0,
        max_attempts=s.failure_max_attempts,
        next_retry_at=next_retry_at(1) if auto_retry else None,
    )
