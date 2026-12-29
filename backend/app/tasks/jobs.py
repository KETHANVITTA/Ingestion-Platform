import uuid

from app.config import get_settings
from app.db import session_scope
from app.failures import make_failure
from app.logging_config import configure_logging, get_logger
from app.models import Job, Stage
from app.pipeline.failure_retry import retry_failures
from app.pipeline.runner import run_job
from app.search.backend import get_backend
from app.search.indexing import index_records, pending_records
from app.tasks.celery_app import celery_app

configure_logging()
log = get_logger(__name__)


@celery_app.task(name="ingest.run_job")
def run_job_task(job_id: str) -> None:
    run_job(uuid.UUID(job_id))


@celery_app.task(name="ingest.retry_failures")
def retry_failures_task(failure_ids: list[str], manual: bool = False) -> dict:
    with session_scope() as s:
        summary = retry_failures(s, failure_ids, get_backend(), manual)
    log.info("failure retry finished", manual=manual, **summary)
    return summary


@celery_app.task(name="ingest.reindex_pending")
def reindex_pending_task() -> int:
    """Outbox sweeper: index records that were committed but never made it into OpenSearch."""
    total = 0
    backend = get_backend()
    while True:
        with session_scope() as s:
            records = pending_records(s, get_settings().index_pending_after_seconds)
            if not records:
                break
            try:
                failed = index_records(s, records, backend)
            except Exception as exc:  # noqa: BLE001
                log.warning("reindex sweep: search backend unavailable", error=str(exc))
                break
            total += len(records) - len(failed)
            if failed:
                # poison documents become tracked failures (retry with backoff -> dead-letter)
                by_id = {r.id: r for r in records}
                for rid, msg in failed.items():
                    job = s.get(Job, by_id[rid].updated_job_id or by_id[rid].created_job_id)
                    if job is not None:
                        s.add(make_failure(job, Stage.INDEX, f"record:{rid}", msg, record_id=rid))
                log.warning("reindex sweep: some documents failed", count=len(failed))
    if total:
        log.info("reindexed pending records", count=total)
    return total
