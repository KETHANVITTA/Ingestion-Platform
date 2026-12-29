"""Search against a REAL OpenSearch. Skipped unless OPENSEARCH_URL is set (CI starts a service container).

    docker run -d -p 9200:9200 -e discovery.type=single-node -e DISABLE_SECURITY_PLUGIN=true \
        opensearchproject/opensearch:2.17.1
    OPENSEARCH_URL=http://localhost:9200 pytest -m opensearch
"""

import os
import uuid

import pytest

from app.canonical import get_schema
from app.pipeline.record_pipeline import RecordPipeline
from app.search.opensearch_backend import OpenSearchBackend
from app.search.query import Filter, SearchRequest, SortSpec, build_query, format_response

pytestmark = [
    pytest.mark.opensearch,
    pytest.mark.skipif(not os.environ.get("OPENSEARCH_URL"), reason="OPENSEARCH_URL not set"),
]

PRODUCTS = [
    dict(sku="MSE-001", name="Acme Wireless Mouse 300", brand="acme", category="electronics", price="19.99", currency="USD", rating=4.5, release_date="2023-03-01", tags="office;wireless", in_stock="yes", description="Ergonomic wireless mouse for office work"),
    dict(sku="MSE-002", name="Globex Wired Mouse 100", brand="globex", category="electronics", price="9.50", currency="USD", rating=3.2, release_date="2021-07-15", tags="office", in_stock="no", description="Simple wired mouse"),
    dict(sku="KBD-001", name="Acme Mechanical Keyboard 750", brand="acme", category="electronics", price="89.00", currency="EUR", rating=4.8, release_date="2024-01-10", tags="gaming;office", in_stock="yes", description="Clicky mechanical keyboard"),
    dict(sku="LMP-001", name="Initech Desk Lamp 200", brand="initech", category="home", price="34.00", currency="USD", rating=4.1, release_date="2022-11-20", tags="home", in_stock="yes", description="Adjustable LED desk lamp"),
    dict(sku="DRL-001", name="Vandelay Cordless Drill 1000", brand="vandelay", category="tools", price="129.90", currency="USD", rating=4.7, release_date="2020-05-05", tags="tools;gaming", in_stock="yes", description="Powerful cordless drill"),
]  # fmt: skip


@pytest.fixture(scope="module")
def backend():
    be = OpenSearchBackend(url=os.environ["OPENSEARCH_URL"], alias=f"records_test_{uuid.uuid4().hex[:8]}")
    be.ensure_index()
    be.ensure_index()  # idempotent
    schema = get_schema()
    pipe = RecordPipeline(schema, [])
    docs = []
    for p in PRODUCTS:
        res = pipe.process(p)
        assert res.ok, res.errors
        docs.append({**res.canonical, "_id": p["sku"], "record_id": p["sku"], "source_id": None, "version": 1,
                     "created_at": "2024-01-01T00:00:00+00:00", "updated_at": "2024-01-01T00:00:00+00:00"})  # fmt: skip
    assert be.bulk_index(docs) == {}
    be.refresh()
    yield be
    be.client.indices.delete(index=be.index_name, ignore=[404])


def run(be, **kw):
    req = SearchRequest(**kw)
    return format_response(req, be.search(build_query(get_schema(), req)))


def skus(res):
    return [h["record"]["sku"] for h in res["hits"]]


def test_full_text_ranks_name_matches_and_highlights(backend):
    res = run(backend, q="wireless mouse")
    assert skus(res)[0] == "MSE-001"
    assert "\u27e6" in res["hits"][0]["highlight"]["name"][0]


def test_full_text_tolerates_typos(backend):
    assert "KBD-001" in skus(run(backend, q="mecanical keyboard"))


def test_exact_sku_lookup_is_case_insensitive(backend):
    assert skus(run(backend, q="kbd-001"))[0] == "KBD-001"


def test_equality_and_multivalue_filters(backend):
    assert set(skus(run(backend, filters=[Filter(field="category", op="eq", value="electronics")]))) == {
        "MSE-001",
        "MSE-002",
        "KBD-001",
    }
    assert set(skus(run(backend, filters=[Filter(field="brand", op="in", value=["Acme", "Initech"])]))) == {
        "MSE-001",
        "KBD-001",
        "LMP-001",
    }
    assert set(skus(run(backend, filters=[Filter(field="tags", op="eq", value="gaming")]))) == {"KBD-001", "DRL-001"}
    assert set(skus(run(backend, filters=[Filter(field="in_stock", op="eq", value=False)]))) == {"MSE-002"}


def test_numeric_and_date_range_filters(backend):
    assert set(skus(run(backend, filters=[Filter(field="price", op="range", gte=10, lte=40)]))) == {
        "MSE-001",
        "LMP-001",
    }
    got = skus(run(backend, filters=[Filter(field="release_date", op="range", gte="2022-01-01", lt="2024-01-01")]))
    assert set(got) == {"MSE-001", "LMP-001"}


def test_filters_combine_with_text(backend):
    res = run(backend, q="mouse", filters=[Filter(field="price", op="range", lte=10)])
    assert skus(res) == ["MSE-002"]


def test_sorting_both_directions_including_text_fields(backend):
    asc = skus(run(backend, sort=[SortSpec(field="price", order="asc")]))
    desc = skus(run(backend, sort=[SortSpec(field="price", order="desc")]))
    assert asc == list(reversed(desc)) and asc[0] == "MSE-002"
    by_name = skus(run(backend, sort=[SortSpec(field="name")]))
    assert by_name == sorted(by_name, key=lambda s: next(p["name"].lower() for p in PRODUCTS if p["sku"] == s))


def test_pagination_is_stable_and_complete(backend):
    p1 = run(backend, sort=[SortSpec(field="price")], size=2, page=1)
    p2 = run(backend, sort=[SortSpec(field="price")], size=2, page=2)
    p3 = run(backend, sort=[SortSpec(field="price")], size=2, page=3)
    assert (p1["total"], p1["pages"]) == (5, 3)
    assert len(skus(p1) + skus(p2) + skus(p3)) == 5 and len(set(skus(p1) + skus(p2) + skus(p3))) == 5


def test_facets(backend):
    f = run(backend)["facets"]
    assert {b["value"]: b["count"] for b in f["category"]} == {"electronics": 3, "home": 1, "tools": 1}
    assert {b["value"] for b in f["brand"]} >= {"Acme", "Globex"}


def test_bulk_index_reports_per_document_errors(backend):
    bad = {"_id": "BAD", "not_in_mapping": 1}  # mapping is strict
    errs = backend.bulk_index([bad])
    assert "BAD" in errs


def test_reindexing_the_same_id_updates_in_place(backend):
    doc = {
        **backend.client.get(index=backend.alias, id="MSE-001")["_source"],
        "_id": "MSE-001",
        "name": "Acme Wireless Mouse 300 v2",
    }
    assert backend.bulk_index([doc]) == {}
    backend.refresh()
    assert run(backend, filters=[Filter(field="sku", op="eq", value="MSE-001")])["hits"][0]["record"]["name"].endswith(
        "v2"
    )
    assert run(backend)["total"] == 5
