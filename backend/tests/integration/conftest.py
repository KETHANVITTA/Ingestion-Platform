import io

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.db import get_engine, reset_engine
from app.models import Base
from app.search.backend import MemoryBackend, set_backend


@pytest.fixture(scope="session", autouse=True)
def _database():
    reset_engine()
    engine = get_engine()
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    engine.dispose()


@pytest.fixture(autouse=True)
def _clean():
    with get_engine().begin() as c:
        c.execute(
            text(
                "TRUNCATE audit_events, failures, rejected_records, records, jobs, mapping_rules, sources RESTART IDENTITY CASCADE"
            )
        )
    backend = MemoryBackend()
    set_backend(backend)
    yield backend
    set_backend(None)


@pytest.fixture
def backend(_clean) -> MemoryBackend:
    return _clean


@pytest.fixture
def client():
    from app.api.main import app

    with TestClient(app) as c:
        yield c


# ---------------------------------------------------------------- helpers
SOURCE = {
    "name": "supplier-a",
    "kind": "file",
    "duplicate_policy": "skip",
    "dedupe": {"exact_keys": ["sku"], "fuzzy": {"fields": ["name"], "threshold": 90, "block_on": ["brand"]}},
    "mapping_rules": [
        {"target_field": "sku", "source_path": "Item Code"},
        {"target_field": "name", "source_path": "Title"},
        {"target_field": "brand", "source_path": "Maker"},
        {"target_field": "price", "source_path": "Price"},
        {"target_field": "currency", "source_path": "Ccy"},
        {"target_field": "weight", "source_path": "Weight"},
        {"target_field": "weight_unit", "source_path": None, "default": "lb"},
        {"target_field": "release_date", "source_path": "Released"},
    ],
}
HEADER = "Item Code,Title,Maker,Price,Ccy,Weight,Released"


def make_source(client, **overrides) -> dict:
    body = {**SOURCE, **overrides}
    r = client.post("/api/sources", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def csv_file(*rows: str, header: str = HEADER) -> bytes:
    return ("\n".join([header, *rows]) + "\n").encode()


def upload(client, source_id: str, content: bytes, name: str = "data.csv", chunk_size: int = 10) -> dict:
    r = client.post(
        f"/api/sources/{source_id}/upload", files={"file": (name, io.BytesIO(content), "text/csv")},
        data={"chunk_size": str(chunk_size)},
    )  # fmt: skip
    assert r.status_code == 202, r.text
    return client.get(f"/api/jobs/{r.json()['id']}").json()  # eager Celery: the job already ran
