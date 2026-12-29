"""Ingestion pipeline against real PostgreSQL; Celery runs eagerly; search is an in-memory fake."""

import uuid

import pytest
from sqlalchemy import func, select

from app.db import session_scope
from app.models import AuditEvent, Failure, Job, Record, RejectedRecord
from tests.integration.conftest import csv_file, make_source, upload

GOOD1 = "ab-100,Acme Widget 3000,acme,$19.99,USD,2,2023-05-01"
GOOD2 = 'ab-200,Acme Gadget,acme,"1,000.00",EUR,500,03/04/2022'


def count(model, *where):
    with session_scope() as s:
        return s.scalar(select(func.count()).select_from(model).where(*where))


def test_csv_ingestion_validates_normalises_and_indexes(client, backend):
    src = make_source(client)
    job = upload(
        client,
        src["id"],
        csv_file(
            GOOD1,
            GOOD2,
            ",No Sku Product,acme,5,USD,1,2023-01-01",  # missing required sku
            "zz-300,Bad Price,acme,cheap,USD,1,2023-01-01",  # price is not a number
            "zz-400,Neg,acme,-5,USD,1,2023-01-01",  # below min
        ),
    )
    assert job["status"] == "completed" and job["progress"] == 100.0
    assert (job["total_records"], job["processed_count"]) == (5, 5)
    assert (job["created_count"], job["rejected_count"], job["failed_count"]) == (2, 3, 0)

    with session_scope() as s:
        recs = {r.canonical["sku"]: r.canonical for r in s.scalars(select(Record))}
    assert set(recs) == {"AB-100", "AB-200"}
    a, b = recs["AB-100"], recs["AB-200"]
    assert a["brand"] == "Acme" and a["price"] == 19.99 and a["weight"] == pytest.approx(0.9072, abs=1e-4)
    assert b["price"] == 1080.0 and b["price_original"] == 1000.0 and b["currency"] == "EUR"
    assert b["weight_unit"] == "lb" and b["release_date"] == "2022-03-04"  # source has lb as the constant unit

    assert len(backend.docs) == 2  # indexed
    assert all(r.index_state == "indexed" for r in _records())

    rej = client.get("/api/rejected", params={"job_id": job["id"]}).json()
    assert rej["total"] == 3
    by_row = {r["row_number"]: r for r in rej["items"]}
    assert {(e["field"], e["code"]) for e in by_row[3]["errors"]} == {("sku", "required")}
    assert ("price", "type") in {(e["field"], e["code"]) for e in by_row[4]["errors"]}
    assert ("price", "min") in {(e["field"], e["code"]) for e in by_row[5]["errors"]}
    assert by_row[4]["raw"]["Price"] == "cheap"  # original input preserved for review


def _records():
    with session_scope() as s:
        return list(s.scalars(select(Record)))


def test_duplicates_within_a_batch_exact_and_fuzzy(client):
    src = make_source(client)
    job = upload(
        client,
        src["id"],
        csv_file(
            GOOD1,
            "AB-100,Different Name Entirely,acme,5,USD,1,2023-01-01",  # exact (same SKU, case-insensitive)
            "xy-777,ACME Widget-3000,acme,19.99,USD,2,2023-05-01",  # fuzzy: same brand, near-identical name
            "xy-888,Garden Hose,globex,9.99,USD,2,2023-05-01",  # unrelated
        ),
        chunk_size=10,
    )
    assert (job["created_count"], job["skipped_count"]) == (2, 2)
    with session_scope() as s:
        events = s.scalars(
            select(AuditEvent).where(AuditEvent.action == "skipped_duplicate").order_by(AuditEvent.id)
        ).all()
    assert [(e.details["match_type"], e.details["score"]) for e in events] == [("exact", 100.0), ("fuzzy", 100.0)]


def test_duplicates_across_chunks_and_across_uploads(client):
    src = make_source(client)
    upload(client, src["id"], csv_file(GOOD1, GOOD2))
    # same data again, plus a duplicate that lands in a later chunk than its original
    rows = [GOOD1, GOOD2] + [f"n-{i:03d},Product {i},brand{i},{i + 1}.00,USD,1,2023-01-01" for i in range(20)] + [GOOD1]
    job = upload(client, src["id"], csv_file(*rows), chunk_size=10)
    assert job["chunks_done"] == 3
    assert (job["created_count"], job["skipped_count"]) == (20, 3)
    assert count(Record) == 22


@pytest.mark.parametrize(
    "policy,expected_name,expected_price,expected_brand",
    [
        ("skip", "Acme Widget 3000", 19.99, "Acme"),
        ("overwrite", "Acme Widget Deluxe", 29.99, None),  # incoming replaces everything, including blanks
        ("merge", "Acme Widget Deluxe", 29.99, "Acme"),  # blanks never erase existing data
    ],
)
def test_duplicate_policy_is_configurable_per_source(client, policy, expected_name, expected_price, expected_brand):
    base = make_source(client, name="base", duplicate_policy="skip")
    upload(client, base["id"], csv_file(GOOD1))
    other = make_source(client, name="other", duplicate_policy=policy)
    job = upload(client, other["id"], csv_file("AB-100,Acme Widget Deluxe,,29.99,USD,2,2023-05-01"))
    rec = _records()[0]
    assert rec.canonical["name"] == expected_name and rec.canonical["price"] == expected_price
    assert rec.canonical["brand"] == expected_brand
    if policy == "skip":
        assert (job["skipped_count"], job["updated_count"], rec.version) == (1, 0, 1)
    else:
        assert (job["updated_count"], job["skipped_count"], rec.version) == (1, 0, 2)
        with session_scope() as s:
            ev = s.scalars(select(AuditEvent).where(AuditEvent.record_id == rec.id).order_by(AuditEvent.id)).all()
        assert [e.action for e in ev] == ["created", "merged" if policy == "merge" else "overwritten"]
        assert "price" in ev[1].details["changed_fields"]


def test_reingesting_the_same_file_is_idempotent(client):
    src = make_source(client, duplicate_policy="merge")
    upload(client, src["id"], csv_file(GOOD1, GOOD2))
    job = upload(client, src["id"], csv_file(GOOD1, GOOD2))
    assert (job["created_count"], job["updated_count"], job["skipped_count"]) == (0, 0, 2)
    assert {r.version for r in _records()} == {1}


def test_large_file_is_processed_in_chunks_with_progress(client):
    src = make_source(client)
    rows = [f"p-{i:05d},Item number {i},brand{i % 7},{1 + i % 50}.50,USD,1,2023-01-01" for i in range(1050)]
    job = upload(client, src["id"], csv_file(*rows), chunk_size=100)
    assert (job["total_records"], job["chunks_total"], job["chunks_done"]) == (1050, 11, 11)
    assert (job["processed_count"], job["created_count"], job["progress"]) == (1050, 1050, 100.0)
    assert count(Record) == 1050


def test_json_and_jsonl_uploads(client):
    src = make_source(
        client,
        name="json-src",
        mapping_rules=[
            {"target_field": "sku", "source_path": "id"},
            {"target_field": "name", "source_path": "product.title"},
            {"target_field": "price", "source_path": "pricing.amount"},
            {"target_field": "currency", "source_path": "pricing.ccy"},
        ],
    )
    body = b'[{"id":"j-1","product":{"title":"Jay One"},"pricing":{"amount":10.5,"ccy":"GBP"}},{"id":"j-2","product":{"title":"Jay Two"},"pricing":{"amount":"x","ccy":"GBP"}}]'
    job = upload(client, src["id"], body, name="d.json")
    assert (job["created_count"], job["rejected_count"]) == (1, 1)
    jl = b'{"id":"j-3","product":{"title":"Jay Three"},"pricing":{"amount":1,"ccy":"USD"}}\n{not json}\n'
    job = upload(client, src["id"], jl, name="d.jsonl")
    assert (job["created_count"], job["rejected_count"]) == (1, 1)
    bad = client.get("/api/rejected", params={"job_id": job["id"]}).json()["items"][0]
    assert bad["errors"][0]["code"] == "parse"
    assert next(r for r in _records() if r.canonical["sku"] == "J-1").canonical["price"] == pytest.approx(13.34)


# ------------------------------------------------------------------ failures & retries
def test_job_resumes_from_checkpoint_after_transient_error(client, monkeypatch):
    """A crash in chunk 3 rolls that chunk back; the retry continues at row 21 with no double counting."""
    from app.pipeline import processor

    src = make_source(client)
    real = processor.ChunkProcessor.process_chunk
    calls = {"n": 0}

    def flaky(self, items, on_error="record"):
        calls["n"] += 1
        if calls["n"] == 3:
            raise ConnectionError("database connection dropped")
        return real(self, items, on_error)

    monkeypatch.setattr(processor.ChunkProcessor, "process_chunk", flaky)
    rows = [f"r-{i:03d},Row {i},b{i},1.00,USD,1,2023-01-01" for i in range(45)]
    job = upload(client, src["id"], csv_file(*rows), chunk_size=10)

    assert job["status"] == "completed" and job["attempt"] == 1
    assert (job["processed_count"], job["created_count"], job["chunks_done"]) == (45, 45, 5)
    assert count(Record) == 45
    fails = client.get("/api/failures", params={"job_id": job["id"]}).json()["items"]
    assert [(f["stage"], f["status"], f["record_ref"]) for f in fails] == [("job", "resolved", "job")]
    assert "database connection dropped" in fails[0]["message"]


def test_job_goes_to_dead_letter_after_max_retries_and_can_be_retried_manually(client, monkeypatch):
    from app.pipeline import processor

    src = make_source(client)
    real = processor.ChunkProcessor.process_chunk
    monkeypatch.setattr(
        processor.ChunkProcessor, "process_chunk", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
    )
    job = upload(client, src["id"], csv_file(GOOD1, GOOD2))

    assert job["status"] == "dead" and job["attempt"] == job["max_retries"] == 3
    assert job["last_error"] == "RuntimeError: boom"
    fails = client.get("/api/failures", params={"job_id": job["id"]}).json()["items"]
    assert len(fails) == 4 and {f["status"] for f in fails} == {"dead"}  # initial run + 3 retries
    assert all(f["stage"] == "job" and f["error_type"] == "RuntimeError" for f in fails)

    dl = client.get("/api/dead-letter").json()
    assert [j["id"] for j in dl["jobs"]] == [job["id"]] and dl["total_jobs"] == 1

    monkeypatch.setattr(processor.ChunkProcessor, "process_chunk", real)  # the "bug" is fixed
    assert client.post(f"/api/jobs/{job['id']}/retry").status_code == 202
    after = client.get(f"/api/jobs/{job['id']}").json()
    assert after["status"] == "completed" and after["created_count"] == 2
    assert client.get("/api/dead-letter").json()["total_jobs"] == 0


def test_permanent_errors_skip_retries(client):
    """A source whose API config is unusable cannot be fixed by retrying: straight to dead-letter."""
    src = make_source(
        client,
        name="api-src",
        kind="api",
        api_config={"url": "https://example.test/x", "headers": {"X-Key": "env:SURELY_NOT_SET_123"}},
    )
    r = client.post(f"/api/sources/{src['id']}/run")
    job = client.get(f"/api/jobs/{r.json()['id']}").json()
    assert job["status"] == "dead" and job["attempt"] == 0
    assert "SURELY_NOT_SET_123" in job["last_error"]
    assert client.get("/api/failures", params={"job_id": job["id"]}).json()["items"][0]["stage"] == "fetch"


def test_unexpected_record_error_becomes_a_failure_and_is_retryable(client, monkeypatch):
    from app.pipeline.record_pipeline import RecordPipeline

    src = make_source(client)
    real = RecordPipeline.process

    def process(self, raw):
        if isinstance(raw, dict) and raw.get("Item Code") == "ab-200":
            raise ValueError("transient bug")
        return real(self, raw)

    monkeypatch.setattr(RecordPipeline, "process", process)
    job = upload(client, src["id"], csv_file(GOOD1, GOOD2))
    assert (job["created_count"], job["failed_count"], job["status"]) == (
        1,
        1,
        "completed",
    )  # one bad record never fails the job

    f = client.get("/api/failures", params={"job_id": job["id"], "status": "open"}).json()["items"][0]
    assert (f["stage"], f["record_ref"], f["error_type"]) == ("transform", "row:2", "ValueError")
    assert f["payload"]["raw"]["Item Code"] == "ab-200" and f["attempts"] == 0

    r = client.post("/api/failures/retry", json={"ids": [f["id"]]})  # still broken -> attempts go up
    assert r.status_code == 202
    again = client.get("/api/failures", params={"job_id": job["id"]}).json()["items"][0]
    assert again["attempts"] == 1 and again["status"] == "open" and "transient bug" in again["message"]

    monkeypatch.setattr(RecordPipeline, "process", real)
    client.post(f"/api/jobs/{job['id']}/retry-failures")
    done = client.get("/api/failures", params={"job_id": job["id"]}).json()["items"][0]
    assert done["status"] == "resolved" and done["resolved_at"]
    j = client.get(f"/api/jobs/{job['id']}").json()
    assert (j["created_count"], j["failed_count"]) == (2, 0) and count(Record) == 2


def test_failure_exhausts_attempts_into_dead_letter(client, monkeypatch):
    from app.pipeline.record_pipeline import RecordPipeline

    src = make_source(client)
    monkeypatch.setattr(RecordPipeline, "process", lambda self, raw: (_ for _ in ()).throw(ValueError("always")))
    job = upload(client, src["id"], csv_file(GOOD1))
    fid = client.get("/api/failures", params={"job_id": job["id"]}).json()["items"][0]["id"]
    for _ in range(4):
        client.post("/api/failures/retry", json={"ids": [fid]})
    f = client.get("/api/failures", params={"job_id": job["id"]}).json()["items"][0]
    assert (f["status"], f["attempts"]) == ("dead", 4)
    dl = client.get("/api/dead-letter").json()
    assert dl["total_failures"] == 1 and dl["failures"][0]["id"] == fid


def test_search_outage_does_not_lose_data_and_recovers(client, backend):
    from app.tasks.jobs import reindex_pending_task

    src = make_source(client)
    backend.down = True
    job = upload(client, src["id"], csv_file(GOOD1, GOOD2))
    assert job["status"] == "completed" and job["created_count"] == 2  # ingestion is independent of search
    assert backend.docs == {} and {r.index_state for r in _records()} == {"pending"}
    f = client.get("/api/failures", params={"job_id": job["id"]}).json()["items"][0]
    assert f["stage"] == "index" and f["record_ref"].startswith("chunk:") and len(f["payload"]["record_ids"]) == 2
    assert client.get("/api/stats").json()["pending_index"] == 2

    backend.down = False
    client.post("/api/failures/retry", json={"ids": [f["id"]]})
    assert len(backend.docs) == 2 and {r.index_state for r in _records()} == {"indexed"}
    assert client.get("/api/failures", params={"job_id": job["id"]}).json()["items"][0]["status"] == "resolved"

    # the sweeper is the safety net when no failure row exists (e.g. crash between commit and index)
    with session_scope() as s:
        s.query(Record).update(
            {"index_state": "pending", "updated_at": func.now() - func.make_interval(0, 0, 0, 0, 0, 5)}
        )
    backend.docs.clear()
    reindex_pending_task()
    assert len(backend.docs) == 2


def test_dead_index_failures_resolve_themselves_once_the_cluster_recovers(client, backend):
    """Outage longer than the retry window: failures go dead, but nothing is lost. When search is back the
    sweeper indexes the records and the reconciler closes the dead failures."""
    from app.scheduling import reconcile_index_failures
    from app.tasks.jobs import reindex_pending_task

    src = make_source(client)
    backend.down = True
    job = upload(client, src["id"], csv_file(GOOD1, GOOD2))
    f = client.get("/api/failures", params={"job_id": job["id"]}).json()["items"][0]
    for _ in range(4):
        client.post("/api/failures/retry", json={"ids": [f["id"]]})
    assert client.get("/api/dead-letter").json()["total_failures"] == 1

    with session_scope() as s:
        assert reconcile_index_failures(s) == 0  # records still pending: nothing to close
    backend.down = False
    with session_scope() as s:
        s.query(Record).update({"updated_at": func.now() - func.make_interval(0, 0, 0, 0, 0, 5)})
    reindex_pending_task()
    with session_scope() as s:
        assert reconcile_index_failures(s) == 1
    assert client.get("/api/dead-letter").json()["total_failures"] == 0
    assert len(backend.docs) == 2


def test_per_document_index_errors_are_tracked_per_record(client, backend):
    src = make_source(client)
    job_probe = upload(client, src["id"], csv_file(GOOD1))
    bad_id = str(_records()[0].id)
    backend.fail_ids = {bad_id}  # OpenSearch will reject this one document from now on
    # an overwrite-policy source changes the record, which forces a re-index of the "bad" doc
    ow = make_source(client, name="ow", duplicate_policy="overwrite")
    job = upload(client, ow["id"], csv_file("AB-100,Renamed Widget,acme,5,USD,1,2023-01-01"))
    f = client.get("/api/failures", params={"job_id": job["id"]}).json()["items"][0]
    assert (f["stage"], f["record_ref"], f["record_id"]) == ("index", f"record:{bad_id}", bad_id)
    assert "injected failure" in f["message"] and job_probe["status"] == "completed"
    assert _records()[0].index_state == "failed"

    backend.fail_ids = set()
    client.post("/api/failures/retry", json={"job_id": job["id"]})
    assert _records()[0].index_state == "indexed" and bad_id in backend.docs
    assert backend.docs[bad_id]["name"] == "Renamed Widget"


def test_cancel_a_running_job_stops_at_next_chunk(client, monkeypatch):
    from app.pipeline import processor

    src = make_source(client)
    real = processor.ChunkProcessor.process_chunk
    state = {"n": 0}

    def cancelling(self, items, on_error="record"):
        state["n"] += 1
        if state["n"] == 2:  # user presses "cancel" while chunk 2 is being processed
            client.post(f"/api/jobs/{self.job.id}/cancel")
        return real(self, items, on_error)

    monkeypatch.setattr(processor.ChunkProcessor, "process_chunk", cancelling)
    rows = [f"c-{i:03d},Cancel {i},b{i},1.00,USD,1,2023-01-01" for i in range(50)]
    job = upload(client, src["id"], csv_file(*rows), chunk_size=10)
    assert job["status"] == "cancelled" and job["chunks_done"] == 2 and count(Record) == 20


# ------------------------------------------------------------------ rejected records
def test_rejected_records_can_be_fixed_and_reprocessed(client):
    src = make_source(client)
    job = upload(
        client,
        src["id"],
        csv_file(GOOD1, "bad-1,Fixable,acme,oops,USD,1,2023-01-01", "bad-2,Hopeless,acme,5,USD,1,not-a-date"),
    )
    rej = client.get("/api/rejected", params={"job_id": job["id"]}).json()["items"]
    assert len(rej) == 2
    fixable = next(r for r in rej if r["raw"]["Item Code"] == "bad-1")
    hopeless = next(r for r in rej if r["raw"]["Item Code"] == "bad-2")

    fixed = {**fixable["raw"], "Price": "12.00"}
    assert client.patch(f"/api/rejected/{fixable['id']}", json={"raw": fixed}).status_code == 200
    res = client.post("/api/rejected/reprocess", json={"ids": [fixable["id"], hopeless["id"]]}).json()
    assert res["count"] == 2 and len(res["job_ids"]) == 1

    rj = client.get(f"/api/jobs/{res['job_ids'][0]}").json()
    assert (rj["kind"], rj["status"], rj["created_count"], rj["rejected_count"]) == (
        "reprocess_rejected",
        "completed",
        1,
        1,
    )
    now = {r["id"]: r for r in client.get("/api/rejected", params={"status": "pending,reprocessed"}).json()["items"]}
    assert now[fixable["id"]]["status"] == "reprocessed"
    assert now[hopeless["id"]]["status"] == "pending" and now[hopeless["id"]]["reprocess_count"] == 1
    assert count(Record) == 2

    assert client.post("/api/rejected/discard", json={"ids": [hopeless["id"]]}).json()["count"] == 1
    assert client.get("/api/rejected").json()["total"] == 0


def test_rejected_job_filters_and_audit_endpoint(client):
    src = make_source(client)
    job = upload(client, src["id"], csv_file(GOOD1, GOOD1, ",x,,,,,"))
    audit = client.get(f"/api/jobs/{job['id']}/audit").json()
    assert [e["action"] for e in audit["items"]] == ["created", "skipped_duplicate"]
    only = client.get(f"/api/jobs/{job['id']}/audit", params={"action": "created"}).json()
    assert only["total"] == 1
    rid = audit["items"][0]["record_id"]
    rec = client.get(f"/api/records/{rid}").json()
    assert rec["canonical"]["sku"] == "AB-100" and len(rec["audit"]) == 2


# ------------------------------------------------------------------ REST API source
def test_api_source_ingestion_with_pagination_auth_and_rate_limit(client, monkeypatch):
    import httpx

    from app.connectors.rest import iter_api_records
    from app.pipeline import runner

    hits = {"n": 0, "auth": set()}

    def handler(req: httpx.Request):
        hits["n"] += 1
        hits["auth"].add(req.headers.get("x-api-key"))
        if hits["n"] == 2:
            return httpx.Response(429, headers={"Retry-After": "1"})
        page = int(req.url.params["page"])
        items = [
            {"id": f"api-{i:03d}", "title": f"API Product {i}", "cost": i + 1, "ccy": "GBP"}
            for i in range((page - 1) * 5, min(page * 5, 12))
        ]
        return httpx.Response(200, json={"results": items})

    monkeypatch.setenv("TEST_API_KEY", "k-123")
    monkeypatch.setattr(
        runner,
        "iter_api_records",
        lambda cfg: iter_api_records(
            cfg, client=httpx.Client(transport=httpx.MockTransport(handler)), sleep=lambda s: None
        ),
    )
    src = make_source(
        client,
        name="mock-api",
        kind="api",
        api_config={
            "url": "https://api.test/products",
            "headers": {"X-API-Key": "env:TEST_API_KEY"},
            "records_path": "results",
            "pagination": {"type": "page", "page_size": 5, "size_param": "per_page"},
        },
        mapping_rules=[
            {"target_field": "sku", "source_path": "id"},
            {"target_field": "name", "source_path": "title"},
            {"target_field": "price", "source_path": "cost"},
            {"target_field": "currency", "source_path": "ccy"},
        ],
    )
    r = client.post(f"/api/sources/{src['id']}/run")
    assert r.status_code == 202
    job = client.get(f"/api/jobs/{r.json()['id']}").json()
    assert (job["status"], job["kind"], job["triggered_by"], job["total_records"]) == (
        "completed",
        "api_ingest",
        "manual",
        None,
    )
    assert (job["created_count"], hits["auth"]) == (12, {"k-123"})
    assert client.get(f"/api/sources/{src['id']}").json()["last_run_at"] is not None
    assert next(rec for rec in _records() if rec.canonical["sku"] == "API-000").canonical["price"] == 1.27


def test_claiming_a_job_is_exclusive(client):
    from app.pipeline.runner import claim_job

    src = make_source(client)
    job = upload(client, src["id"], csv_file(GOOD1))
    assert claim_job(uuid.UUID(job["id"])) is False  # already completed
    with session_scope() as s:
        s.get(Job, uuid.UUID(job["id"])).status = "queued"
    assert claim_job(uuid.UUID(job["id"])) is True
    assert claim_job(uuid.UUID(job["id"])) is False  # a duplicate delivery loses the race


def test_failures_filters_and_pagination(client, monkeypatch):
    from app.pipeline.record_pipeline import RecordPipeline

    src = make_source(client)
    monkeypatch.setattr(RecordPipeline, "process", lambda self, raw: (_ for _ in ()).throw(ValueError("x")))
    job = upload(client, src["id"], csv_file(*[f"a-{i:03d},N{i},b,1,USD,1,2023-01-01" for i in range(30)]))
    page = client.get("/api/failures", params={"job_id": job["id"], "size": 10, "page": 2, "stage": "transform"}).json()
    assert page["total"] == 30 and len(page["items"]) == 10 and page["page"] == 2
    assert client.get("/api/failures", params={"stage": "index"}).json()["total"] == 0
    assert Failure.__tablename__ == "failures" and RejectedRecord.__tablename__ == "rejected_records"
