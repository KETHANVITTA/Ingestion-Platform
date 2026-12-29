"""Outbox-style indexing: Postgres holds the truth, `Record.index_state` tracks what OpenSearch has."""

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import IndexState, Record, utcnow
from app.search.backend import SearchBackend


def build_doc(r: Record) -> dict[str, Any]:
    return {
        **r.canonical,
        "_id": str(r.id),
        "record_id": str(r.id),
        "source_id": str(r.source_id) if r.source_id else None,
        "version": r.version,
        "created_at": r.created_at.isoformat(),
        "updated_at": r.updated_at.isoformat(),
    }


def index_records(session: Session, records: list[Record], backend: SearchBackend) -> dict[uuid.UUID, str]:
    """Bulk-index records and update their index_state. Returns {record_id: error} for failures.

    Raises if the backend is unreachable; callers decide whether that fails the job or is left
    for the pending-index sweeper (records stay in state `pending`)."""
    if not records:
        return {}
    errors = backend.bulk_index([build_doc(r) for r in records])
    now = utcnow()
    failed: dict[uuid.UUID, str] = {}
    for r in records:
        msg = errors.get(str(r.id))
        if msg is None:
            r.index_state, r.indexed_at = IndexState.INDEXED.value, now
        else:
            r.index_state = IndexState.FAILED.value
            failed[r.id] = msg
    return failed


def pending_records(session: Session, older_than_seconds: int, limit: int = 500) -> list[Record]:
    from datetime import timedelta

    cutoff = utcnow() - timedelta(seconds=older_than_seconds)
    q = (
        select(Record)
        .where(Record.index_state == IndexState.PENDING.value, Record.updated_at < cutoff)
        .order_by(Record.updated_at)
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    return list(session.scalars(q))
