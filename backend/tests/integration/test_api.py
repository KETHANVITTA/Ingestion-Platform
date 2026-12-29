import io
import uuid

import pytest
from sqlalchemy import select

from app.db import session_scope
from app.models import Job, Record
from tests.integration.conftest import SOURCE, csv_file, make_source, upload


def test_source_crud_and_unique_names(client):
    s = make_source(client)
    assert client.get(f"/api/sources/{s['id']}").json()["mapping_rules"][0] == {
        "target_field": "sku", "source_path": "Item Code", "default": None, "transforms": []}  # fmt: skip
    assert client.post("/api/sources", json=SOURCE).status_code == 409
    upd = client.put(
        f"/api/sources/{s['id']}",
        json={**SOURCE, "duplicate_policy": "merge", "mapping_rules": SOURCE["mapping_rules"][:2]},
    )
    assert (
        upd.status_code == 200 and upd.json()["duplicate_policy"] == "merge" and len(upd.json()["mapping_rules"]) == 2
    )
    assert [x["name"] for x in client.get("/api/sources").json()] == ["supplier-a"]
    assert client.delete(f"/api/sources/{s['id']}").status_code == 204
    assert client.get(f"/api/sources/{s['id']}").status_code == 404


@pytest.mark.parametrize(
    "patch,fragment",
    [
        ({"mapping_rules": [{"target_field": "bogus", "source_path": "x"}]}, "not a mappable canonical field"),
        ({"mapping_rules": [{"target_field": "price_original", "source_path": "x"}]}, "not a mappable canonical field"),
        (
            {
                "mapping_rules": [
                    {"target_field": "sku", "source_path": "a"},
                    {"target_field": "sku", "source_path": "b"},
                ]
            },
            "appears twice",
        ),
        ({"mapping_rules": [{"target_field": "sku"}]}, "needs a source_path or a default"),
        (
            {"mapping_rules": [{"target_field": "sku", "source_path": "a", "transforms": ["reverse"]}]},
            "unknown transform",
        ),
        ({"dedupe": {"exact_keys": ["nope"]}}, "not a canonical field"),
        ({"kind": "api"}, "need api_config"),
        ({"schedule_enabled": True, "schedule_interval_seconds": 60}, "cannot have api_config or a schedule"),
    ],
)
def test_source_validation_errors_are_specific(client, patch, fragment):
    r = client.post("/api/sources", json={**SOURCE, **patch})
    assert r.status_code == 422 and fragment in str(r.json())


def test_schedule_validation_and_next_run(client):
    api = {"kind": "api", "api_config": {"url": "https://x.test/a"}, "mapping_rules": []}
    both = client.post(
        "/api/sources",
        json={**SOURCE, **api, "schedule_enabled": True, "schedule_cron": "* * * * *", "schedule_interval_seconds": 60},
    )
    assert both.status_code == 422 and "exactly one" in str(both.json())
    bad = client.post("/api/sources", json={**SOURCE, **api, "schedule_enabled": True, "schedule_cron": "not cron"})
    assert bad.status_code == 422 and "invalid cron" in str(bad.json())
    ok = client.post("/api/sources", json={**SOURCE, **api, "schedule_enabled": True, "schedule_cron": "0 * * * *"})
    assert ok.status_code == 201 and ok.json()["next_run_at"].endswith(":00:00Z")
    off = client.put(f"/api/sources/{ok.json()['id']}", json={**SOURCE, **api, "schedule_enabled": False})
    assert off.json()["next_run_at"] is None and off.json()["schedule_cron"] is None


def test_api_secrets_are_masked_and_preserved_on_update(client):
    body = {
        **SOURCE,
        "kind": "api",
        "mapping_rules": [],
        "api_config": {
            "url": "https://x.test/a",
            "headers": {"Authorization": "Bearer top-secret", "X-Key": "env:MY_KEY"},
        },
    }
    s = client.post("/api/sources", json=body).json()
    assert s["api_config"]["headers"] == {"Authorization": "********", "X-Key": "env:MY_KEY"}
    body["api_config"]["headers"]["Authorization"] = "********"  # the UI sends the placeholder back
    body["description"] = "edited"
    client.put(f"/api/sources/{s['id']}", json=body)
    from app.models import Source

    with session_scope() as db:
        assert db.get(Source, uuid.UUID(s["id"])).api_config["headers"]["Authorization"] == "Bearer top-secret"


def test_upload_validation(client):
    s = make_source(client)

    def post(sid, name, data):
        return client.post(f"/api/sources/{sid}/upload", files={"file": (name, io.BytesIO(data), "x/y")})

    assert post(s["id"], "a.xlsx", b"x").status_code == 415
    assert post(s["id"], "a.csv", b"").status_code == 400
    assert post(uuid.uuid4(), "a.csv", b"x").status_code == 404
    api = make_source(client, name="api", kind="api", api_config={"url": "https://x.test"}, mapping_rules=[])
    assert post(api["id"], "a.csv", b"x\n1\n").status_code == 400
    assert client.post(f"/api/sources/{s['id']}/run").status_code == 400  # file sources cannot be "run"


def test_uploaded_filenames_are_sanitised(client):
    s = make_source(client)
    job = upload(client, s["id"], csv_file("a-001,Name,b,1,USD,1,2023-01-01"), name="../../etc/pass wd.csv")
    assert job["original_filename"] == "pass_wd.csv"
    with session_scope() as db:
        assert "/etc/" not in db.get(Job, uuid.UUID(job["id"])).file_path


def test_schema_endpoint_describes_fields_for_the_ui(client):
    sc = client.get("/api/schema").json()
    assert "sku" in sc["mappable_fields"] and "price_original" not in sc["mappable_fields"]
    f = {x["name"]: x for x in sc["fields"]}
    assert f["name"]["fulltext"] and f["category"]["facet"] and not f["url"]["filterable"] and not f["tags"]["sortable"]


def test_job_listing_cancel_and_retry_rules(client):
    s = make_source(client)
    done = upload(client, s["id"], csv_file("a-001,Name,b,1,USD,1,2023-01-01"))
    with session_scope() as db:
        queued = Job(id=uuid.uuid4(), source_id=uuid.UUID(s["id"]), kind="file_ingest", status="queued", chunk_size=10)
        db.add(queued)
    page = client.get("/api/jobs").json()
    assert (
        page["total"] == 2
        and page["items"][0]["id"] == str(queued.id)
        and page["items"][0]["source_name"] == "supplier-a"
    )
    assert client.get("/api/jobs", params={"status": "completed"}).json()["total"] == 1
    assert client.post(f"/api/jobs/{done['id']}/retry").status_code == 409
    assert client.post(f"/api/jobs/{done['id']}/cancel").status_code == 409
    assert client.post(f"/api/jobs/{queued.id}/cancel").json()["status"] == "cancelled"
    assert client.post(f"/api/jobs/{uuid.uuid4()}/retry").status_code == 404


def test_stats_and_reindex(client, backend):
    s = make_source(client)
    upload(client, s["id"], csv_file("a-001,Name,b,1,USD,1,2023-01-01", ",bad,,,,,"))
    st = client.get("/api/stats").json()
    assert (st["records"], st["pending_rejected"], st["pending_index"], st["jobs_by_status"]) == (
        1,
        1,
        0,
        {"completed": 1},
    )
    assert client.post("/api/admin/reindex").json()["count"] == 1
    assert client.get("/api/stats").json()["pending_index"] == 1


def test_deleting_a_source_keeps_its_records(client):
    s = make_source(client)
    upload(client, s["id"], csv_file("a-001,Name,b,1,USD,1,2023-01-01"))
    client.delete(f"/api/sources/{s['id']}")
    with session_scope() as db:
        recs = db.scalars(select(Record)).all()
        assert len(recs) == 1 and recs[0].source_id is None


# ------------------------------------------------------------------ search endpoint
class StubSearch:
    def __init__(self):
        self.bodies = []
        self.raise_error = False

    def search(self, body):
        if self.raise_error:
            raise ConnectionError("down")
        self.bodies.append(body)
        return {"took": 1, "hits": {"total": {"value": 0}, "hits": []}}

    def ensure_index(self): ...
    def health(self):
        return {"status": "green"}  # noqa: E704


def test_search_endpoint_translates_requests(client):
    from app.search.backend import set_backend

    stub = StubSearch()
    set_backend(stub)
    r = client.post(
        "/api/search",
        json={
            "q": "mouse",
            "filters": [{"field": "brand", "op": "in", "value": ["Acme"]}],
            "sort": [{"field": "price", "order": "desc"}],
            "page": 2,
            "size": 10,
        },
    )
    assert r.status_code == 200 and r.json()["total"] == 0 and r.json()["page"] == 2
    body = stub.bodies[0]
    assert body["from"] == 10 and body["query"]["bool"]["filter"] == [{"terms": {"brand.keyword": ["Acme"]}}]

    bad = client.post("/api/search", json={"filters": [{"field": "nope", "op": "eq", "value": 1}]})
    assert bad.status_code == 422 and "unknown" in bad.json()["detail"]
    assert client.post("/api/search", json={"size": 1000}).status_code == 422  # pydantic bound

    stub.raise_error = True
    assert client.post("/api/search", json={}).status_code == 503


def test_health_endpoints(client):
    assert client.get("/health").json() == {"status": "ok", "service": "api"}
    r = client.get("/health/ready")
    assert r.status_code == 200 and r.json() == {"status": "ok", "postgres": "ok", "redis": "ok", "opensearch": "ok"}
    assert client.get("/health", headers={"x-request-id": "abc"}).headers["x-request-id"] == "abc"


def test_openapi_documents_every_main_endpoint(client):
    paths = client.get("/openapi.json").json()["paths"]
    for p in [
        "/api/sources/{source_id}/upload",
        "/api/search",
        "/api/jobs/{job_id}/retry",
        "/api/failures/retry",
        "/api/dead-letter",
        "/api/rejected/reprocess",
        "/health/ready",
    ]:
        assert p in paths, p
