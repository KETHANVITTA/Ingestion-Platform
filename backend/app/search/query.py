"""Translate API search requests into OpenSearch query DSL (pure functions, unit-tested)."""

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.canonical import CanonicalSchema, FieldSpec

HL_PRE, HL_POST = "\u27e6", "\u27e7"  # rendered safely by the UI (no HTML injection)
MAX_WINDOW = 10_000

META_FIELDS: dict[str, str] = {  # name -> kind
    "source_id": "keyword", "created_at": "datetime", "updated_at": "datetime", "version": "number",
}  # fmt: skip


class SearchValidationError(ValueError):
    pass


class Filter(BaseModel):
    field: str
    op: Literal["eq", "in", "range", "exists"] = "eq"
    value: Any = None  # eq: scalar, in: list
    gte: Any = None
    lte: Any = None
    gt: Any = None
    lt: Any = None


class SortSpec(BaseModel):
    field: str
    order: Literal["asc", "desc"] = "asc"


class SearchRequest(BaseModel):
    q: str | None = None
    filters: list[Filter] = Field(default_factory=list)
    sort: list[SortSpec] = Field(default_factory=list)
    page: int = Field(default=1, ge=1)
    size: int = Field(default=20, ge=1, le=100)
    facets: bool = True


def _kind(schema: CanonicalSchema, name: str) -> tuple[str, FieldSpec | None]:
    if name in META_FIELDS:
        return META_FIELDS[name], None
    spec = schema.field_map.get(name)
    if spec is None or not spec.search.index:
        raise SearchValidationError(f"unknown or non-searchable field '{name}'")
    t = spec.type
    kind = {
        "integer": "number", "float": "number", "money": "number", "quantity": "number",
        "date": "date", "datetime": "datetime", "boolean": "boolean",
    }.get(t, "text" if spec.search.fulltext else "keyword")  # fmt: skip
    return kind, spec


def _term_field(name: str, kind: str) -> str:
    return f"{name}.keyword" if kind == "text" else name


def _coerce(kind: str, v: Any, field: str) -> Any:
    try:
        if kind == "number":
            if isinstance(v, bool):
                raise ValueError
            return float(v)
        if kind == "boolean":
            if isinstance(v, bool):
                return v
            if str(v).lower() in ("true", "1", "yes"):
                return True
            if str(v).lower() in ("false", "0", "no"):
                return False
            raise ValueError
        if kind == "date":
            return date.fromisoformat(str(v)[:10]).isoformat()
        if kind == "datetime":
            datetime.fromisoformat(str(v).replace("Z", "+00:00"))
            return str(v)
        return str(v)
    except (TypeError, ValueError):
        raise SearchValidationError(f"invalid value {v!r} for field '{field}' ({kind})") from None


def _filter_clause(schema: CanonicalSchema, f: Filter) -> dict[str, Any]:
    kind, _ = _kind(schema, f.field)
    target = _term_field(f.field, kind)
    if f.op == "exists":
        return {"exists": {"field": f.field}}
    if f.op == "eq":
        if f.value is None:
            raise SearchValidationError(f"filter on '{f.field}' needs a value")
        return {"term": {target: _coerce(kind, f.value, f.field)}}
    if f.op == "in":
        if not isinstance(f.value, list) or not f.value:
            raise SearchValidationError(f"'in' filter on '{f.field}' needs a non-empty list")
        return {"terms": {target: [_coerce(kind, v, f.field) for v in f.value]}}
    # range
    if kind not in ("number", "date", "datetime"):
        raise SearchValidationError(f"range filters are not supported on '{f.field}'")
    bounds = {k: _coerce(kind, getattr(f, k), f.field) for k in ("gte", "lte", "gt", "lt") if getattr(f, k) is not None}
    if not bounds:
        raise SearchValidationError(f"range filter on '{f.field}' needs gte/lte/gt/lt")
    return {"range": {f.field: bounds}}


def build_query(schema: CanonicalSchema, req: SearchRequest) -> dict[str, Any]:
    if (req.page - 1) * req.size + req.size > MAX_WINDOW:
        raise SearchValidationError(f"results beyond {MAX_WINDOW} are not reachable; narrow your filters")

    text_fields = [f"{s.name}^{s.search.boost}" for s in schema.fields if s.search.fulltext and s.search.index]
    exact_fields = [s for s in schema.fields if s.search.keyword_boost and s.search.index]

    must: list[dict[str, Any]] = []
    q = (req.q or "").strip()
    if q:
        should: list[dict[str, Any]] = [
            {"multi_match": {"query": q, "fields": text_fields, "fuzziness": "AUTO", "operator": "and"}}
        ]
        should += [{"term": {s.name: {"value": q, "boost": s.search.keyword_boost}}} for s in exact_fields]
        must.append({"bool": {"should": should, "minimum_should_match": 1}})

    filters = [_filter_clause(schema, f) for f in req.filters]

    sort: list[Any] = []
    for s in req.sort:
        if s.field == "_score":
            sort.append({"_score": {"order": s.order}})
            continue
        kind, spec = _kind(schema, s.field)
        if spec is not None and spec.type == "list":
            raise SearchValidationError(f"cannot sort by list field '{s.field}'")
        sort.append({_term_field(s.field, kind): {"order": s.order, "missing": "_last"}})
    if not sort:
        sort.append({"_score": {"order": "desc"}} if q else {"updated_at": {"order": "desc"}})
    sort.append({"record_id": {"order": "asc"}})  # deterministic paging

    body: dict[str, Any] = {
        "from": (req.page - 1) * req.size,
        "size": req.size,
        "track_total_hits": True,
        "query": {"bool": {"must": must or [{"match_all": {}}], "filter": filters}},
        "sort": sort,
    }
    if q:
        body["highlight"] = {
            "pre_tags": [HL_PRE], "post_tags": [HL_POST], "fragment_size": 200,
            "fields": {s.name: {"number_of_fragments": 1} for s in schema.fields if s.search.fulltext},
        }  # fmt: skip
    if req.facets:
        body["aggs"] = {
            s.name: {"terms": {"field": _term_field(s.name, "text" if s.search.fulltext else "keyword"), "size": 20}}
            for s in schema.fields
            if s.search.facet and s.search.index
        }
    return body


def format_response(req: SearchRequest, raw: dict[str, Any]) -> dict[str, Any]:
    total = raw["hits"]["total"]["value"]
    hits = []
    for h in raw["hits"]["hits"]:
        hits.append(
            {"id": h["_id"], "score": h.get("_score"), "record": h["_source"], "highlight": h.get("highlight", {})}
        )
    facets = {
        name: [{"value": b.get("key_as_string", b["key"]), "count": b["doc_count"]} for b in agg["buckets"]]
        for name, agg in raw.get("aggregations", {}).items()
    }
    return {
        "total": total,
        "page": req.page,
        "size": req.size,
        "pages": max(1, -(-total // req.size)),
        "took_ms": raw.get("took"),
        "hits": hits,
        "facets": facets,
    }
