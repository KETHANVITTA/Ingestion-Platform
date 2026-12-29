"""Chunk processor: map/normalise/validate -> dedupe against existing records -> persist.

One call handles one chunk inside the caller's transaction. It never commits; the job runner
commits data + job counters + checkpoint together so a crash can resume without double counting.
"""

import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.canonical import get_schema
from app.config import get_settings
from app.logging_config import get_logger
from app.models import (
    AuditEvent,
    Failure,
    FailureStatus,
    IndexState,
    Job,
    Record,
    RejectedRecord,
    RejectedStatus,
    Source,
    Stage,
    utcnow,
)
from app.pipeline.dedupe import (
    Candidate,
    DedupeConfig,
    DedupeIndex,
    block_key,
    exact_key,
    resolve_duplicate,
)
from app.pipeline.mapping import Rule
from app.pipeline.record_pipeline import RecordPipeline
from app.retry import next_retry_at

log = get_logger(__name__)


@dataclass
class Item:
    row: int  # 1-based position in the input sequence
    raw: Any
    rejected_id: uuid.UUID | None = None  # set when re-processing a rejected record


@dataclass
class ChunkStats:
    created: int = 0
    updated: int = 0
    skipped: int = 0
    rejected: int = 0
    failed: int = 0

    def add(self, other: "ChunkStats") -> None:
        for k in ("created", "updated", "skipped", "rejected", "failed"):
            setattr(self, k, getattr(self, k) + getattr(other, k))


@dataclass
class ChunkResult:
    stats: ChunkStats = field(default_factory=ChunkStats)
    touched: list[Record] = field(default_factory=list)  # need (re-)indexing


@dataclass
class SourceRuntime:
    source_id: uuid.UUID
    policy: str
    dedupe: DedupeConfig
    pipeline: RecordPipeline

    @classmethod
    def load(cls, session: Session, source_id: uuid.UUID) -> "SourceRuntime":
        src = session.get(Source, source_id)
        if src is None:
            raise LookupError(f"source {source_id} no longer exists")
        rules = [
            Rule(r.target_field, r.source_path, r.default_value, list(r.transforms or []))
            for r in sorted(src.mapping_rules, key=lambda r: r.position)
        ]
        return cls(
            source_id=src.id,
            policy=src.duplicate_policy,
            dedupe=DedupeConfig.model_validate(src.dedupe_config or {}),
            pipeline=RecordPipeline(get_schema(), rules, src.auto_map_same_name),
        )


class ChunkProcessor:
    def __init__(self, session: Session, rt: SourceRuntime, job: Job):
        self.s = session
        self.rt = rt
        self.job = job
        self.settings = get_settings()

    # ------------------------------------------------------------------ public
    def process_chunk(self, items: list[Item], on_error: str = "record") -> ChunkResult:
        """on_error="record": unexpected exceptions become Failure rows. "raise": propagate (retries)."""
        res = ChunkResult()
        rejected_rows = {
            r.id: r
            for r in self.s.scalars(
                select(RejectedRecord).where(RejectedRecord.id.in_([i.rejected_id for i in items if i.rejected_id]))
            )
        }
        valid: list[tuple[Item, dict[str, Any]]] = []
        for it in items:
            try:
                out = self.rt.pipeline.process(it.raw)
            except Exception as exc:  # noqa: BLE001 - a bug/edge case must not kill the whole chunk
                self._handle_unexpected(it, Stage.TRANSFORM, exc, res, on_error)
                continue
            rej = rejected_rows.get(it.rejected_id) if it.rejected_id else None
            if not out.ok:
                res.stats.rejected += 1
                if rej is not None:  # still invalid after reprocessing: update the existing row
                    rej.errors = out.errors
                    rej.reprocess_count += 1
                else:
                    self.s.add(
                        RejectedRecord(
                            job_id=self.job.id, source_id=self.rt.source_id, row_number=it.row,
                            raw=_jsonable(it.raw), errors=out.errors,
                        )
                    )  # fmt: skip
                continue
            assert out.canonical is not None
            valid.append((it, out.canonical))

        index = self._build_index([c for _, c in valid])
        by_id: dict[uuid.UUID, Record] = self._records_by_id
        audit: list[AuditEvent] = []
        for it, canonical in valid:
            try:
                self._resolve_one(it, canonical, index, by_id, res, audit, rejected_rows)
            except Exception as exc:  # noqa: BLE001
                self._handle_unexpected(it, Stage.DEDUPE, exc, res, on_error)
        self.s.add_all(audit)
        self.s.flush()
        return res

    # ------------------------------------------------------------------ internals
    def _build_index(self, canon: list[dict[str, Any]]) -> DedupeIndex:
        cfg = self.rt.dedupe
        index = DedupeIndex(cfg)
        self._records_by_id: dict[uuid.UUID, Record] = {}
        keys = {k for c in canon if (k := exact_key(cfg, c))}
        blocks = {b for c in canon if (b := block_key(cfg, c))}
        found: list[Record] = []
        if keys:
            found += self.s.scalars(select(Record).where(Record.dedupe_key.in_(keys)))
        for b in blocks:
            found += self.s.scalars(
                select(Record)
                .where(Record.block_key == b)
                .order_by(Record.updated_at.desc())
                .limit(self.settings.fuzzy_max_candidates)
            )
        for r in found:
            if r.id not in self._records_by_id:
                self._records_by_id[r.id] = r
                index.add(Candidate(str(r.id), r.canonical, r.dedupe_key, r.block_key))
        return index

    def _resolve_one(self, it, canonical, index, by_id, res: ChunkResult, audit, rejected_rows) -> None:
        cfg, now = self.rt.dedupe, utcnow()
        dkey, bkey = exact_key(cfg, canonical), block_key(cfg, canonical)
        match = index.find(canonical, dkey, bkey)
        rej = rejected_rows.get(it.rejected_id) if it.rejected_id else None

        if match is None:
            rec = Record(
                id=uuid.uuid4(), source_id=self.rt.source_id, canonical=canonical, dedupe_key=dkey,
                block_key=bkey, version=1, index_state=IndexState.PENDING.value,
                created_job_id=self.job.id, updated_job_id=self.job.id, created_at=now, updated_at=now,
            )  # fmt: skip
            self.s.add(rec)
            by_id[rec.id] = rec
            index.add(Candidate(str(rec.id), canonical, dkey, bkey))
            res.touched.append(rec)
            res.stats.created += 1
            audit.append(self._event("created", rec.id, {"row": it.row}))
        else:
            rec = by_id[uuid.UUID(match.record_id)]
            r = resolve_duplicate(self.rt.policy, rec.canonical, canonical, self.rt.dedupe.merge_prefer)
            details = {
                "row": it.row, "match_type": match.match_type, "score": match.score,
                "policy": self.rt.policy, "incoming_sku": canonical.get("sku"),
            }  # fmt: skip
            if r.action == "skipped":
                res.stats.skipped += 1
                audit.append(self._event("skipped_duplicate", rec.id, details))
            else:
                rec.canonical = r.canonical  # reassign: JSONB in-place mutation is not tracked
                rec.dedupe_key = exact_key(cfg, r.canonical)
                rec.block_key = block_key(cfg, r.canonical)
                rec.version += 1
                rec.updated_at, rec.updated_job_id = now, self.job.id
                rec.index_state = IndexState.PENDING.value
                index.add(Candidate(str(rec.id), r.canonical, rec.dedupe_key, rec.block_key))
                if rec not in res.touched:
                    res.touched.append(rec)
                res.stats.updated += 1
                audit.append(self._event(r.action, rec.id, {**details, "changed_fields": r.changed_fields}))
        if rej is not None:
            rej.status = RejectedStatus.REPROCESSED.value
            rej.reprocess_count += 1

    def _event(self, action: str, record_id: uuid.UUID, details: dict[str, Any]) -> AuditEvent:
        return AuditEvent(
            job_id=self.job.id, source_id=self.rt.source_id, record_id=record_id, action=action,
            details=details,
        )  # fmt: skip

    def _handle_unexpected(self, it: Item, stage: Stage, exc: Exception, res: ChunkResult, mode: str) -> None:
        if mode == "raise":
            raise exc
        log.error("record failed", job_id=str(self.job.id), row=it.row, stage=stage.value, error=str(exc))
        s = self.settings
        self.s.add(
            Failure(
                job_id=self.job.id, source_id=self.rt.source_id,
                record_ref=f"rejected:{it.rejected_id}" if it.rejected_id else f"row:{it.row}",
                stage=stage.value, error_type=type(exc).__name__, message=str(exc)[:2000],
                payload={"raw": _jsonable(it.raw), "row": it.row,
                         "rejected_id": str(it.rejected_id) if it.rejected_id else None},
                status=FailureStatus.OPEN.value, attempts=0, max_attempts=s.failure_max_attempts,
                next_retry_at=next_retry_at(1),
            )
        )  # fmt: skip
        res.stats.failed += 1


def _jsonable(raw: Any) -> Any:
    """Raw rows must be storable as JSONB (csv rows are dicts of str; json may hold anything)."""
    import json

    try:
        return json.loads(json.dumps(raw, default=str))
    except (TypeError, ValueError):  # pragma: no cover
        return {"__raw__": str(raw)}
