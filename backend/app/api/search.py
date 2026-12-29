import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.canonical import get_schema
from app.db import get_db
from app.failures import JOB_LEVEL_STAGES
from app.logging_config import get_logger
from app.models import AuditEvent, Failure, FailureStatus, Job, Record, RejectedRecord
from app.schemas import ActionResult, RecordOut, SchemaFieldOut, SchemaOut, Stats
from app.search.backend import get_backend
from app.search.query import SearchRequest, SearchValidationError, build_query, format_response

router = APIRouter(prefix="/api", tags=["search"])
log = get_logger(__name__)


@router.post("/search", summary="Full-text search with structured filters, sorting and pagination")
def search(req: SearchRequest):
    """
    * `q` - full-text query over name / brand / description (fuzzy), exact boost on SKU
    * `filters` - `eq`, `in` (multi-value), `range` (`gte`/`lte`/`gt`/`lt`, numbers and ISO dates), `exists`
    * `sort` - any non-list field, or `_score`
    * `page` / `size` - up to 10,000 results reachable
    """
    try:
        body = build_query(get_schema(), req)
    except SearchValidationError as e:
        raise HTTPException(422, str(e)) from None
    try:
        raw = get_backend().search(body)
    except Exception as e:  # noqa: BLE001
        log.error("search backend error", error=str(e))
        raise HTTPException(503, "search is temporarily unavailable") from None
    return format_response(req, raw)


@router.get("/schema", response_model=SchemaOut, summary="Canonical schema (drives mapping and search UIs)")
def canonical_schema():
    sc = get_schema()
    fields = []
    for f in sc.fields:
        searchable = f.search.index
        fields.append(
            SchemaFieldOut(
                name=f.name,
                type=f.type,
                required=f.required,
                description=f.description,
                filterable=searchable,
                sortable=searchable and f.type != "list",
                facet=f.search.facet and searchable,
                fulltext=f.search.fulltext,
                computed=f.computed,
            )  # fmt: skip
        )
    return SchemaOut(
        name=sc.name, version=sc.version, description=sc.description, fields=fields,
        mappable_fields=[f.name for f in sc.fields if not f.computed],
    )  # fmt: skip


@router.get("/records/{record_id}", response_model=RecordOut, summary="A canonical record with its audit trail")
def get_record(record_id: uuid.UUID, db: Session = Depends(get_db)):
    rec = db.get(Record, record_id)
    if rec is None:
        raise HTTPException(404, "record not found")
    events = db.scalars(select(AuditEvent).where(AuditEvent.record_id == record_id).order_by(AuditEvent.id)).all()
    return RecordOut(
        id=rec.id, source_id=rec.source_id, canonical=rec.canonical, version=rec.version,
        index_state=rec.index_state, created_at=rec.created_at, updated_at=rec.updated_at,
        audit=[
            {"action": e.action, "job_id": str(e.job_id), "details": e.details, "at": e.created_at.isoformat()}
            for e in events
        ],
    )  # fmt: skip


@router.get("/stats", response_model=Stats, summary="Counters for the dashboard header")
def stats(db: Session = Depends(get_db)):
    def n(model, *where) -> int:
        return db.scalar(select(func.count()).select_from(model).where(*where)) or 0

    by_status = dict(db.execute(select(Job.status, func.count()).group_by(Job.status)).all())
    return Stats(
        records=n(Record),
        jobs_by_status=by_status,
        open_failures=n(Failure, Failure.status == FailureStatus.OPEN.value, Failure.stage.not_in(JOB_LEVEL_STAGES)),
        dead_failures=n(Failure, Failure.status == FailureStatus.DEAD.value),
        pending_rejected=n(RejectedRecord, RejectedRecord.status == "pending"),
        pending_index=n(Record, Record.index_state != "indexed"),
    )


@router.post(
    "/admin/reindex",
    response_model=ActionResult,
    status_code=202,
    tags=["admin"],
    summary="Rebuild the search index from PostgreSQL",
)
def reindex_all(db: Session = Depends(get_db)):
    """Marks every record `pending`; the scheduler's index sweeper re-indexes them in batches."""
    n = db.execute(update(Record).values(index_state="pending")).rowcount
    db.commit()
    return ActionResult(message=f"{n} records queued for re-indexing", count=n)
