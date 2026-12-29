"""OpenSearch implementation of SearchBackend: index/mapping management, bulk indexing, search."""

from typing import Any

from opensearchpy import OpenSearch, helpers
from opensearchpy.exceptions import NotFoundError, RequestError

from app.canonical import CanonicalSchema, get_schema
from app.config import get_settings
from app.logging_config import get_logger

log = get_logger(__name__)


def build_mapping(schema: CanonicalSchema) -> dict[str, Any]:
    props: dict[str, Any] = {
        "record_id": {"type": "keyword"},
        "source_id": {"type": "keyword"},
        "version": {"type": "integer"},
        "created_at": {"type": "date"},
        "updated_at": {"type": "date"},
    }
    kw = {"type": "keyword", "normalizer": "lowercase_norm"}
    for f in schema.fields:
        if not f.search.index:
            props[f.name] = {"type": "keyword", "index": False, "doc_values": False}
            continue
        t = f.type
        if t == "integer":
            props[f.name] = {"type": "integer"}
        elif t in ("float", "money", "quantity"):
            props[f.name] = {"type": "double"}
        elif t == "boolean":
            props[f.name] = {"type": "boolean"}
        elif t in ("date", "datetime"):
            props[f.name] = {"type": "date", "format": "strict_date_optional_time||yyyy-MM-dd"}
        elif f.search.fulltext:
            props[f.name] = {"type": "text", "fields": {"keyword": {**kw, "ignore_above": 256}}}
        else:  # string, email, url, currency_code, list<string>
            props[f.name] = dict(kw)
    return {"dynamic": "strict", "properties": props}


class OpenSearchBackend:
    def __init__(self, url: str | None = None, schema: CanonicalSchema | None = None, alias: str | None = None):
        s = get_settings()
        self.alias = alias or s.opensearch_index
        self.schema = schema or get_schema()
        self.client = OpenSearch(hosts=[url or s.opensearch_url], timeout=30, max_retries=2, retry_on_timeout=True)

    @property
    def index_name(self) -> str:
        return f"{self.alias}-v{self.schema.version}"

    def ensure_index(self) -> None:
        """Create the versioned index + alias if missing; add new fields additively if it exists."""
        mapping = build_mapping(self.schema)
        if not self.client.indices.exists(index=self.index_name):
            try:
                self.client.indices.create(
                    index=self.index_name,
                    body={
                        "settings": {
                            "number_of_shards": 1,
                            "number_of_replicas": 0,
                            "analysis": {
                                "normalizer": {
                                    "lowercase_norm": {"type": "custom", "filter": ["lowercase", "asciifolding"]}
                                }
                            },
                        },
                        "mappings": mapping,
                        "aliases": {self.alias: {}},
                    },
                )
                log.info("index created", index=self.index_name)
                return
            except RequestError as e:
                if "resource_already_exists" not in str(e):  # raced with another starter
                    raise
        current = self.client.indices.get_mapping(index=self.index_name)[self.index_name]["mappings"]
        missing = {k: v for k, v in mapping["properties"].items() if k not in current.get("properties", {})}
        if missing:
            self.client.indices.put_mapping(index=self.index_name, body={"properties": missing})
            log.info("index mapping extended", fields=list(missing))

    def bulk_index(self, docs: list[dict[str, Any]]) -> dict[str, str]:
        if not docs:
            return {}
        actions = [{"_op_type": "index", "_index": self.alias, **d} for d in docs]
        _, errors = helpers.bulk(self.client, actions, raise_on_error=False, refresh=False, chunk_size=500)
        out: dict[str, str] = {}
        for item in errors:
            op = next(iter(item.values()))
            err = op.get("error")
            out[str(op["_id"])] = (err.get("reason") or str(err)) if isinstance(err, dict) else str(err)
        return out

    def search(self, body: dict[str, Any]) -> dict[str, Any]:
        try:
            return self.client.search(index=self.alias, body=body)
        except NotFoundError:
            self.ensure_index()
            return self.client.search(index=self.alias, body=body)

    def refresh(self) -> None:
        self.client.indices.refresh(index=self.alias)

    def health(self) -> dict[str, Any]:
        h = self.client.cluster.health(timeout="3s")
        return {"status": h["status"]}
