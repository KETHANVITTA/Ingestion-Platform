import pytest

from app.canonical import get_schema
from app.search.opensearch_backend import build_mapping
from app.search.query import Filter, SearchRequest, SearchValidationError, SortSpec, build_query, format_response

S = get_schema()


def q(**kw):
    return build_query(S, SearchRequest(**kw))


def test_empty_request_matches_all_sorted_by_recency():
    b = q()
    assert b["query"]["bool"]["must"] == [{"match_all": {}}]
    assert b["sort"][0] == {"updated_at": {"order": "desc"}}
    assert b["from"] == 0 and b["size"] == 20 and "highlight" not in b


def test_full_text_searches_text_fields_with_boosts_and_sku_exact_match():
    b = q(q="wireless mouse")
    should = b["query"]["bool"]["must"][0]["bool"]["should"]
    mm = should[0]["multi_match"]
    assert mm["query"] == "wireless mouse" and "name^3.0" in mm["fields"] and "brand^2.0" in mm["fields"]
    assert mm["fuzziness"] == "AUTO"
    assert {"term": {"sku": {"value": "wireless mouse", "boost": 8}}} in should
    assert b["sort"][0] == {"_score": {"order": "desc"}}
    assert "name" in b["highlight"]["fields"]


def test_equality_multivalue_range_and_date_range_filters():
    b = q(
        filters=[
            Filter(field="category", op="eq", value="Tools"),
            Filter(field="brand", op="in", value=["Acme", "Globex"]),
            Filter(field="price", op="range", gte=10, lte="99.5"),
            Filter(field="release_date", op="range", gte="2023-01-01", lt="2024-01-01"),
            Filter(field="in_stock", op="eq", value="true"),
            Filter(field="rating", op="exists"),
        ]
    )
    f = b["query"]["bool"]["filter"]
    assert f[0] == {"term": {"category": "Tools"}}
    assert f[1] == {"terms": {"brand.keyword": ["Acme", "Globex"]}}  # text field -> exact sub-field
    assert f[2] == {"range": {"price": {"gte": 10.0, "lte": 99.5}}}
    assert f[3] == {"range": {"release_date": {"gte": "2023-01-01", "lt": "2024-01-01"}}}
    assert f[4] == {"term": {"in_stock": True}}
    assert f[5] == {"exists": {"field": "rating"}}


def test_sorting_maps_text_fields_to_keyword_and_adds_tiebreaker():
    b = q(sort=[SortSpec(field="name", order="asc"), SortSpec(field="price", order="desc")])
    assert b["sort"][0] == {"name.keyword": {"order": "asc", "missing": "_last"}}
    assert b["sort"][1] == {"price": {"order": "desc", "missing": "_last"}}
    assert b["sort"][-1] == {"record_id": {"order": "asc"}}


def test_pagination():
    b = q(page=3, size=25)
    assert (b["from"], b["size"]) == (50, 25)
    with pytest.raises(SearchValidationError, match="not reachable"):
        q(page=101, size=100)


def test_facets_use_keyword_subfields_and_can_be_disabled():
    b = q()
    assert b["aggs"]["brand"]["terms"]["field"] == "brand.keyword"
    assert b["aggs"]["category"]["terms"]["field"] == "category"
    assert "aggs" not in q(facets=False)


@pytest.mark.parametrize(
    "kwargs,msg",
    [
        ({"filters": [Filter(field="nope", op="eq", value=1)]}, "unknown"),
        ({"filters": [Filter(field="url", op="eq", value="x")]}, "non-searchable"),
        ({"filters": [Filter(field="price", op="range")]}, "needs gte"),
        ({"filters": [Filter(field="price", op="range", gte="abc")]}, "invalid value"),
        ({"filters": [Filter(field="release_date", op="range", gte="yesterday")]}, "invalid value"),
        ({"filters": [Filter(field="brand", op="range", gte="a")]}, "not supported"),
        ({"filters": [Filter(field="brand", op="in", value=[])]}, "non-empty list"),
        ({"filters": [Filter(field="brand", op="eq")]}, "needs a value"),
        ({"sort": [SortSpec(field="tags")]}, "list field"),
        ({"sort": [SortSpec(field="nope")]}, "unknown"),
    ],
)
def test_invalid_requests_are_rejected_with_clear_errors(kwargs, msg):
    with pytest.raises(SearchValidationError, match=msg):
        q(**kwargs)


def test_mapping_is_strict_and_covers_every_indexed_field():
    m = build_mapping(S)
    assert m["dynamic"] == "strict"
    p = m["properties"]
    assert p["name"]["type"] == "text" and p["name"]["fields"]["keyword"]["type"] == "keyword"
    assert p["price"]["type"] == "double" and p["release_date"]["type"] == "date" and p["in_stock"]["type"] == "boolean"
    assert p["sku"]["normalizer"] == "lowercase_norm"
    assert p["url"]["index"] is False
    assert set(S.names) | {"record_id", "source_id", "version", "created_at", "updated_at"} == set(p)


def test_format_response():
    raw = {
        "took": 3,
        "hits": {
            "total": {"value": 45},
            "hits": [{"_id": "1", "_score": 1.2, "_source": {"sku": "A"}, "highlight": {"name": ["⟦x⟧"]}}],
        },
        "aggregations": {
            "brand": {"buckets": [{"key": "Acme", "doc_count": 4}]},
            "in_stock": {"buckets": [{"key": 1, "key_as_string": "true", "doc_count": 2}]},
        },
    }
    out = format_response(SearchRequest(size=20), raw)
    assert out["total"] == 45 and out["pages"] == 3
    assert out["hits"][0]["record"] == {"sku": "A"} and out["hits"][0]["highlight"]["name"] == ["⟦x⟧"]
    assert out["facets"] == {"brand": [{"value": "Acme", "count": 4}], "in_stock": [{"value": "true", "count": 2}]}
