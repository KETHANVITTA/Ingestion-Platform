"""The documented demo: ingest every file in sample-data/ plus the mock partner API over real HTTP,
and check the numbers the README quotes. The expected figures follow from how the data is generated
(scripts/generate_sample_data.py)."""

import csv
import importlib.util
import json
import re
import socket
import threading
import time
from pathlib import Path

import pytest
import uvicorn
from sqlalchemy import select

from app.db import session_scope
from app.models import AuditEvent, Record

ROOT = Path(__file__).resolve().parents[3]
SAMPLES = ROOT / "sample-data"
STATS = ("status", "total_records", "created_count", "updated_count", "skipped_count", "rejected_count", "failed_count")


@pytest.fixture
def mock_api(monkeypatch):
    monkeypatch.setenv("MOCK_API_KEY", "demo-key")
    monkeypatch.setenv("MOCK_FLAKY_ONCE", "1")
    spec = importlib.util.spec_from_file_location("mock_api_app", ROOT / "mock-api" / "app.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(mod.app, host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(50):
        if server.started:
            break
        time.sleep(0.1)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    t.join(timeout=5)


def _upload(client, sid, filename):
    with open(SAMPLES / filename, "rb") as fh:
        r = client.post(f"/api/sources/{sid}/upload", files={"file": (filename, fh)}, data={"chunk_size": "25"})
    assert r.status_code == 202, r.text
    return client.get(f"/api/jobs/{r.json()['id']}").json()


def test_demo_walkthrough(client, backend, mock_api):
    ids = {}
    for cfg in json.loads((SAMPLES / "demo_sources.json").read_text()):
        if cfg["kind"] == "api":
            cfg["api_config"]["url"] = f"{mock_api}/v1/products"
        r = client.post("/api/sources", json=cfg)
        assert r.status_code == 201, r.text
        ids[cfg["name"]] = r.json()["id"]

    # 1. Supplier A: 80 clean rows + 3 exact dups + 2 fuzzy dups + 1 near-miss + 8 invalid
    a = _upload(client, ids["Supplier A (CSV)"], "supplier_a.csv")
    assert {k: a[k] for k in STATS} == dict(status="completed", total_records=94, created_count=81, updated_count=0,
                                            skipped_count=5, rejected_count=8, failed_count=0)  # fmt: skip
    with session_scope() as s:
        skipped = s.scalars(select(AuditEvent).where(AuditEvent.action == "skipped_duplicate")).all()
        kinds = sorted(e.details["match_type"] for e in skipped)
        recs = {r.canonical["sku"]: r.canonical for r in s.scalars(select(Record))}
    # rows are shuffled, so "first one wins": which member of a pair is kept depends on arrival order
    assert kinds == ["exact"] * 3 + ["fuzzy"] * 2
    assert "DIS-TNCT-001" in recs  # same brand/type but different model number: NOT a duplicate

    # normalisation: every valid-looking supplier A row must come out canonical
    checked = 0
    with open(SAMPLES / "supplier_a.csv", newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            rec = recs.get(row["Item Code"].strip().upper())
            if (
                rec is None
                or not re.fullmatch(r"\d\d/\d\d/\d{4}", row["Released"])
                or row["Item Code"].startswith("DUP")
            ):
                continue
            m, d, y = row["Released"].split("/")
            assert rec["release_date"] == f"{y}-{m}-{d}"
            assert rec["brand"] == row["Maker"].title() and rec["category"] == row["Category"].lower()
            assert rec["currency"] == "USD" and rec["weight_unit"] == "lb"
            assert rec["tags"] == row["Tags"].lower().split(";") and isinstance(rec["in_stock"], bool)
            checked += 1
    assert checked >= 70

    # 2. Supplier B: 30 overlap with A (3 of those invalid) -> merged; 40 new
    b = _upload(client, ids["Supplier B (JSON)"], "supplier_b.json")
    assert {k: b[k] for k in STATS} == dict(status="completed", total_records=70, created_count=40, updated_count=27,
                                            skipped_count=0, rejected_count=3, failed_count=0)  # fmt: skip

    # 3. Supplier C: JSONL with one broken line, overwrite policy
    c = _upload(client, ids["Supplier C (JSONL)"], "supplier_c.jsonl")
    assert (c["created_count"], c["rejected_count"]) == (6, 1)
    parse_err = client.get("/api/rejected", params={"job_id": c["id"]}).json()["items"][0]
    assert parse_err["errors"][0]["code"] == "parse"

    # 4. REST API: pagination (3 pages), API key from env, a one-off 503 retried; 6 overlap C, 20 overlap B
    r = client.post(f"/api/sources/{ids['Partner API (mock)']}/run")
    api = client.get(f"/api/jobs/{r.json()['id']}").json()
    assert (api["status"], api["created_count"], api["updated_count"], api["rejected_count"]) == (
        "completed",
        24,
        26,
        0,
    )

    st = client.get("/api/stats").json()
    assert (st["records"], st["pending_rejected"], st["pending_index"]) == (151, 12, 0)
    assert len(backend.docs) == 151
    prices = [d["price"] for d in backend.docs.values()]
    assert all(isinstance(p, float) and p > 0 for p in prices)  # everything normalised to USD
