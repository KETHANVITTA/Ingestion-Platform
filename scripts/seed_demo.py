#!/usr/bin/env python3
"""Load the demo: create the four demo sources, ingest the sample files, run the mock API source.

Standard library only, so it runs anywhere:
    python scripts/seed_demo.py --base-url http://localhost:8080
or inside Compose:   docker compose --profile demo run --rm seed
"""

import argparse
import json
import mimetypes
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "sample-data"


def call(base: str, method: str, path: str, body=None, files=None):
    headers, data = {}, None
    if files:
        boundary = uuid.uuid4().hex
        parts = []
        for name, (fname, content) in files.items():
            ctype = mimetypes.guess_type(fname)[0] or "application/octet-stream"
            parts.append(
                f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{fname}"\r\n'
                f"Content-Type: {ctype}\r\n\r\n".encode() + content + b"\r\n"
            )
        data = b"".join(parts) + f"--{boundary}--\r\n".encode()
        headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
    elif body is not None:
        data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
    req = urllib.request.Request(base + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            raw = r.read()
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        sys.exit(f"{method} {path} -> HTTP {e.code}: {e.read().decode()[:500]}")


def wait_for_api(base: str, timeout: int = 120) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(base + "/health", timeout=3):
                return
        except Exception:  # noqa: BLE001
            time.sleep(2)
    sys.exit(f"API at {base} did not become healthy")


def wait_job(base: str, job_id: str, timeout: int = 300) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = call(base, "GET", f"/api/jobs/{job_id}")
        if job["status"] in ("completed", "dead", "cancelled"):
            return job
        time.sleep(1)
    sys.exit(f"job {job_id} did not finish in {timeout}s")


def summarize(label: str, j: dict) -> None:
    print(
        f"  {label:<22} {j['status']:<10} total={j['total_records']} created={j['created_count']} "
        f"updated={j['updated_count']} skipped={j['skipped_count']} rejected={j['rejected_count']} failed={j['failed_count']}"
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://localhost:8080")
    base = ap.parse_args().base_url.rstrip("/")
    wait_for_api(base)

    existing = {s["name"]: s for s in call(base, "GET", "/api/sources")}
    ids = {}
    print("Sources:")
    for cfg in json.loads((SAMPLES / "demo_sources.json").read_text()):
        if cfg["name"] in existing:
            ids[cfg["name"]] = existing[cfg["name"]]["id"]
            print(f"  {cfg['name']}: already exists")
            continue
        ids[cfg["name"]] = call(base, "POST", "/api/sources", cfg)["id"]
        print(f"  {cfg['name']}: created")

    print("Ingestion:")
    for source, filename in [("Supplier A (CSV)", "supplier_a.csv"), ("Supplier B (JSON)", "supplier_b.json"), ("Supplier C (JSONL)", "supplier_c.jsonl")]:
        job = call(base, "POST", f"/api/sources/{ids[source]}/upload", files={"file": (filename, (SAMPLES / filename).read_bytes())})
        summarize(filename, wait_job(base, job["id"]))
    job = call(base, "POST", f"/api/sources/{ids['Partner API (mock)']}/run")
    summarize("Partner API (mock)", wait_job(base, job["id"]))

    stats = call(base, "GET", "/api/stats")
    print(f"\nDone: {stats['records']} records, {stats['pending_rejected']} rejected records waiting for review.")
    print("Open the UI, search for 'wireless mouse', then review Failures -> Rejected records.")


if __name__ == "__main__":
    main()
