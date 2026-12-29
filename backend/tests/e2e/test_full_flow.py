"""End-to-end test against a RUNNING stack (docker compose up). Skipped unless E2E_BASE_URL is set.

    docker compose up -d --build --wait
    E2E_BASE_URL=http://localhost:8080 pytest tests/e2e -m e2e

Uses only the public HTTP API (through the nginx proxy), the real worker, real Redis, real OpenSearch.
"""

import json
import os
import time
from pathlib import Path

import httpx
import pytest

BASE = os.environ.get("E2E_BASE_URL")
ROOT = Path(__file__).resolve().parents[3]
SAMPLES = ROOT / "sample-data"
pytestmark = [pytest.mark.e2e, pytest.mark.skipif(not BASE, reason="E2E_BASE_URL not set")]


@pytest.fixture(scope="module")
def http():
    with httpx.Client(base_url=BASE, timeout=60) as c:
        yield c


def wait_job(http, job_id, timeout=120):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = http.get(f"/api/jobs/{job_id}").json()
        if job["status"] in ("completed", "dead", "cancelled"):
            return job
        time.sleep(1)
    raise AssertionError(f"job {job_id} did not finish: {job}")


def wait_indexed(http, expected, timeout=60):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if http.post("/api/search", json={"size": 1}).json()["total"] >= expected:
            return
        time.sleep(1)
    raise AssertionError("records were not indexed in time")


def test_full_pipeline_through_the_real_stack(http):
    r = http.get("/healthz")
    assert r.status_code == 200
    assert http.get("/health/ready").json()["status"] == "ok"

    suffix = str(int(time.time()))
    ids = {}
    for cfg in json.loads((SAMPLES / "demo_sources.json").read_text()):
        cfg["name"] = f"{cfg['name']} e2e-{suffix}"
        resp = http.post("/api/sources", json=cfg)
        assert resp.status_code == 201, resp.text
        ids[cfg["name"].split(" e2e-")[0]] = resp.json()["id"]

    def upload(name, filename):
        with open(SAMPLES / filename, "rb") as fh:
            resp = http.post(f"/api/sources/{ids[name]}/upload", files={"file": (filename, fh)})
        assert resp.status_code == 202, resp.text
        return wait_job(http, resp.json()["id"])

    a = upload("Supplier A (CSV)", "supplier_a.csv")
    assert a["status"] == "completed" and a["rejected_count"] == 8 and a["skipped_count"] == 5
    b = upload("Supplier B (JSON)", "supplier_b.json")
    assert (b["status"], b["rejected_count"]) == ("completed", 3)
    assert upload("Supplier C (JSONL)", "supplier_c.jsonl")["status"] == "completed"
    api = http.post(f"/api/sources/{ids['Partner API (mock)']}/run").json()
    assert wait_job(http, api["id"])["status"] == "completed"

    wait_indexed(http, expected=1)
    # --- search: full text, filters, sort, pagination
    res = http.post("/api/search", json={"q": "wireless mouse", "size": 5}).json()
    assert res["total"] > 0 and "hits" in res and "facets" in res
    res = http.post("/api/search", json={
        "filters": [{"field": "price", "op": "range", "gte": 100, "lte": 300}],
        "sort": [{"field": "price", "order": "asc"}], "size": 10}).json()  # fmt: skip
    prices = [h["record"]["price"] for h in res["hits"]]
    assert prices == sorted(prices) and all(100 <= p <= 300 for p in prices)

    # --- rejected records are reviewable and reprocessable
    rej = http.get("/api/rejected", params={"job_id": a["id"]}).json()
    assert rej["total"] == 8 and all(r["errors"] for r in rej["items"])
    assert http.post("/api/rejected/reprocess", json={"job_id": a["id"]}).status_code == 202
