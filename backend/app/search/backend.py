"""Search backend protocol + a trivial in-memory implementation used by tests."""

from typing import Any, Protocol


class SearchBackend(Protocol):
    def ensure_index(self) -> None: ...

    def bulk_index(self, docs: list[dict[str, Any]]) -> dict[str, str]:
        """Index docs (each has `_id`). Returns {doc_id: error_message} for the ones that failed.
        Raises if the cluster as a whole is unreachable."""

    def search(self, body: dict[str, Any]) -> dict[str, Any]: ...

    def health(self) -> dict[str, Any]: ...


class MemoryBackend:
    """Stores docs in a dict. Failure injection helps test retry behaviour."""

    def __init__(self) -> None:
        self.docs: dict[str, dict[str, Any]] = {}
        self.fail_ids: set[str] = set()
        self.down = False

    def ensure_index(self) -> None:
        pass

    def bulk_index(self, docs: list[dict[str, Any]]) -> dict[str, str]:
        if self.down:
            raise ConnectionError("search backend is down")
        errors = {}
        for d in docs:
            if d["_id"] in self.fail_ids:
                errors[d["_id"]] = "injected failure"
            else:
                self.docs[d["_id"]] = d
        return errors

    def search(self, body: dict[str, Any]) -> dict[str, Any]:  # pragma: no cover
        raise NotImplementedError("use a real OpenSearch for search queries")

    def health(self) -> dict[str, Any]:
        return {"status": "down" if self.down else "green"}


_backend: SearchBackend | None = None


def get_backend() -> SearchBackend:
    global _backend
    if _backend is None:
        from app.search.opensearch_backend import OpenSearchBackend

        _backend = OpenSearchBackend()
    return _backend


def set_backend(b: SearchBackend | None) -> None:
    global _backend
    _backend = b
