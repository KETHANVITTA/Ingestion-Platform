import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.db import session_scope
from app.failures import make_failure
from app.job_service import compute_next_run
from app.models import Failure, Job, Source, Stage, utcnow
from app.scheduling import due_failure_ids, enqueue_due_sources, reap_stale_jobs
from tests.integration.conftest import make_source


def api_source(client, **kw):
    return make_source(
        client,
        name=kw.pop("name", "sched"),
        kind="api",
        api_config={"url": "https://x.test/a"},
        mapping_rules=[],
        schedule_enabled=True,
        schedule_interval_seconds=kw.pop("interval", 60),
        **kw,
    )


def make_job(source_id, **kw):
    with session_scope() as s:
        j = Job(id=uuid.uuid4(), source_id=uuid.UUID(source_id), kind="api_ingest", chunk_size=10, **kw)
        s.add(j)
    return j.id


def test_due_sources_get_a_job_and_next_run_moves_forward(client):
    src = api_source(client)
    with session_scope() as s:
        s.get(Source, uuid.UUID(src["id"])).next_run_at = utcnow() - timedelta(seconds=5)
    with session_scope() as s:
        jobs = enqueue_due_sources(s)
        assert len(jobs) == 1 and jobs[0].triggered_by == "schedule" and jobs[0].kind == "api_ingest"
    with session_scope() as s:
        assert s.get(Source, uuid.UUID(src["id"])).next_run_at > utcnow()
        assert enqueue_due_sources(s) == []  # not due any more


def test_scheduler_does_not_pile_up_runs_while_one_is_active(client):
    src = api_source(client)
    make_job(src["id"], status="running")
    with session_scope() as s:
        s.get(Source, uuid.UUID(src["id"])).next_run_at = utcnow() - timedelta(seconds=5)
    with session_scope() as s:
        assert enqueue_due_sources(s) == []
        assert s.get(Source, uuid.UUID(src["id"])).next_run_at > utcnow()  # the skipped slot is dropped


def test_disabled_schedule_never_runs(client):
    src = api_source(client)
    client.put(
        f"/api/sources/{src['id']}", json={**client.get(f"/api/sources/{src['id']}").json(), "schedule_enabled": False}
    )
    with session_scope() as s:
        assert enqueue_due_sources(s) == []


def test_compute_next_run_cron_and_interval():
    s = Source(schedule_enabled=True, schedule_cron="*/15 * * * *")
    after = utcnow().replace(minute=7, second=0, microsecond=0)
    assert compute_next_run(s, after).minute == 15
    assert compute_next_run(Source(schedule_enabled=True, schedule_interval_seconds=90), after) == after + timedelta(
        seconds=90
    )
    assert compute_next_run(Source(schedule_enabled=False, schedule_interval_seconds=90), after) is None


@pytest.mark.parametrize("attempt,expected_status", [(0, "retry_scheduled"), (3, "dead")])
def test_reaper_handles_jobs_whose_worker_died(client, attempt, expected_status):
    src = api_source(client)
    jid = make_job(
        src["id"], status="running", attempt=attempt, max_retries=3, heartbeat_at=utcnow() - timedelta(minutes=10)
    )
    fresh = make_job(src["id"], status="running", heartbeat_at=utcnow())
    with session_scope() as s:
        requeued = reap_stale_jobs(s)
    with session_scope() as s:
        j = s.get(Job, jid)
        assert j.status == expected_status and "heartbeat" in j.last_error
        assert s.get(Job, fresh).status == "running"
    assert (jid in [r.id for r in requeued]) == (expected_status == "retry_scheduled")


def test_reaper_reenqueues_jobs_lost_in_the_queue(client):
    src = api_source(client)
    lost = make_job(src["id"], status="queued", queued_at=utcnow() - timedelta(hours=1))
    recent = make_job(src["id"], status="queued", queued_at=utcnow())
    with session_scope() as s:
        ids = [j.id for j in reap_stale_jobs(s)]
    assert lost in ids and recent not in ids


def test_due_failures_respect_backoff_attempt_limit_and_stage(client):
    src = api_source(client)
    jid = make_job(src["id"], status="completed")
    past, future = utcnow() - timedelta(seconds=1), utcnow() + timedelta(hours=1)
    with session_scope() as s:
        job = s.get(Job, jid)
        rows = {}
        for name, kw in {
            "due": dict(stage=Stage.INDEX),
            "later": dict(stage=Stage.INDEX),
            "exhausted": dict(stage=Stage.INDEX),
            "job_level": dict(stage=Stage.JOB),
            "dead": dict(stage=Stage.DEDUPE),
        }.items():
            f = make_failure(job, kw["stage"], name, "err")
            f.next_retry_at = future if name == "later" else past
            if name == "exhausted":
                f.attempts = f.max_attempts
            if name == "dead":
                f.status = "dead"
            s.add(f)
            rows[name] = f
        s.flush()
        expected = str(rows["due"].id)
    with session_scope() as s:
        assert due_failure_ids(s) == [expected]
        assert s.scalar(select(Failure.id).where(Failure.record_ref == "job_level")) is not None


def test_scheduler_tick_runs_a_due_source_end_to_end(client, monkeypatch):
    import httpx

    from app import scheduler_main
    from app.connectors.rest import iter_api_records
    from app.pipeline import runner

    handler = lambda req: httpx.Response(200, json=[{"sku": "sch-001", "name": "Scheduled", "price": 3}])  # noqa: E731
    monkeypatch.setattr(
        runner,
        "iter_api_records",
        lambda cfg: iter_api_records(cfg, client=httpx.Client(transport=httpx.MockTransport(handler))),
    )
    src = api_source(client)
    with session_scope() as s:
        s.get(Source, uuid.UUID(src["id"])).next_run_at = utcnow() - timedelta(seconds=1)
    scheduler_main.tick()
    job = client.get("/api/jobs").json()["items"][0]
    assert (job["triggered_by"], job["status"], job["created_count"]) == ("schedule", "completed", 1)
