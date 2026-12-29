import re
import shutil
import uuid
from pathlib import Path

from croniter import croniter
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_or_404
from app.canonical import get_schema
from app.config import get_settings
from app.db import get_db
from app.job_service import compute_next_run, create_api_job, create_file_job
from app.models import MappingRule, Source
from app.pipeline.normalize import STRING_OPS
from app.pipeline.readers import UnsupportedFormat, detect_format
from app.schemas import MASK, JobOut, MappingRuleIn, SourceIn, SourceOut
from app.tasks.dispatch import enqueue_job

router = APIRouter(prefix="/api/sources", tags=["sources"])


# ------------------------------------------------------------------ conversions
def mask_headers(cfg: dict | None) -> dict | None:
    if not cfg:
        return cfg
    out = dict(cfg)
    out["headers"] = {k: (v if str(v).startswith("env:") else MASK) for k, v in (cfg.get("headers") or {}).items()}
    return out


def to_out(src: Source) -> SourceOut:
    return SourceOut(
        id=src.id, name=src.name, kind=src.kind, description=src.description,
        auto_map_same_name=src.auto_map_same_name, duplicate_policy=src.duplicate_policy,
        dedupe=src.dedupe_config or {}, api_config=mask_headers(src.api_config),
        schedule_enabled=src.schedule_enabled, schedule_cron=src.schedule_cron,
        schedule_interval_seconds=src.schedule_interval_seconds, next_run_at=src.next_run_at,
        last_run_at=src.last_run_at,
        mapping_rules=[
            MappingRuleIn(
                target_field=r.target_field,
                source_path=r.source_path,
                default=r.default_value,
                transforms=r.transforms or [],
            )
            for r in src.mapping_rules
        ],
        created_at=src.created_at, updated_at=src.updated_at,
    )  # fmt: skip


def _validate(body: SourceIn) -> None:
    schema = get_schema()
    mappable = {f.name for f in schema.fields if not f.computed}
    problems: list[str] = []
    seen: set[str] = set()
    for r in body.mapping_rules:
        if r.target_field not in mappable:
            problems.append(f"mapping target '{r.target_field}' is not a mappable canonical field")
        if r.target_field in seen:
            problems.append(f"mapping target '{r.target_field}' appears twice")
        seen.add(r.target_field)
        if not r.source_path and r.default is None:
            problems.append(f"mapping for '{r.target_field}' needs a source_path or a default value")
        for t in r.transforms:
            if t not in STRING_OPS:
                problems.append(f"unknown transform '{t}' (use {sorted(STRING_OPS)})")
    names = set(schema.names)
    for f in body.dedupe.exact_keys + (
        body.dedupe.fuzzy.fields + body.dedupe.fuzzy.block_on if body.dedupe.fuzzy else []
    ):
        if f not in names:
            problems.append(f"dedupe field '{f}' is not a canonical field")
    if body.kind == "api" and body.api_config is None:
        problems.append("api sources need api_config")
    if body.kind == "file" and (body.api_config or body.schedule_enabled):
        problems.append("file sources cannot have api_config or a schedule")
    if body.schedule_enabled:
        if bool(body.schedule_cron) == bool(body.schedule_interval_seconds):
            problems.append("a schedule needs exactly one of schedule_cron or schedule_interval_seconds")
        if body.schedule_cron and not croniter.is_valid(body.schedule_cron):
            problems.append(f"invalid cron expression '{body.schedule_cron}'")
    if problems:
        raise HTTPException(422, problems)


def _apply(src: Source, body: SourceIn) -> None:
    old_headers = (src.api_config or {}).get("headers", {})
    src.name, src.kind, src.description = body.name.strip(), body.kind, body.description
    src.auto_map_same_name, src.duplicate_policy = body.auto_map_same_name, body.duplicate_policy
    src.dedupe_config = body.dedupe.model_dump()
    cfg = body.api_config.model_dump() if body.api_config else None
    if cfg:  # keep stored secrets when the UI sends the masked placeholder back
        cfg["headers"] = {k: (old_headers.get(k, v) if v == MASK else v) for k, v in cfg["headers"].items()}
    src.api_config = cfg
    src.schedule_enabled = body.schedule_enabled
    src.schedule_cron = body.schedule_cron if body.schedule_enabled else None
    src.schedule_interval_seconds = body.schedule_interval_seconds if body.schedule_enabled else None
    src.next_run_at = compute_next_run(src)
    src.mapping_rules.clear()
    for i, r in enumerate(body.mapping_rules):
        src.mapping_rules.append(
            MappingRule(position=i, target_field=r.target_field, source_path=r.source_path or None,
                        default_value=r.default, transforms=r.transforms)
        )  # fmt: skip


# ------------------------------------------------------------------ CRUD
@router.get("", response_model=list[SourceOut], summary="List sources")
def list_sources(db: Session = Depends(get_db)):
    return [to_out(s) for s in db.scalars(select(Source).order_by(Source.name))]


@router.post("", response_model=SourceOut, status_code=201, summary="Create a source")
def create_source(body: SourceIn, db: Session = Depends(get_db)):
    _validate(body)
    src = Source(id=uuid.uuid4())
    _apply(src, body)
    db.add(src)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, f"a source named '{body.name}' already exists") from None
    return to_out(src)


@router.get("/{source_id}", response_model=SourceOut)
def get_source(source_id: uuid.UUID, db: Session = Depends(get_db)):
    return to_out(get_or_404(db, Source, source_id, "source"))


@router.put("/{source_id}", response_model=SourceOut, summary="Replace a source's configuration")
def update_source(source_id: uuid.UUID, body: SourceIn, db: Session = Depends(get_db)):
    _validate(body)
    src = get_or_404(db, Source, source_id, "source")
    _apply(src, body)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, f"a source named '{body.name}' already exists") from None
    return to_out(src)


@router.delete("/{source_id}", status_code=204, summary="Delete a source (its jobs and failures too; records are kept)")
def delete_source(source_id: uuid.UUID, db: Session = Depends(get_db)):
    db.delete(get_or_404(db, Source, source_id, "source"))
    db.commit()


# ------------------------------------------------------------------ ingestion triggers
@router.post("/{source_id}/run", response_model=JobOut, status_code=202, summary="Run an API source now")
def run_now(source_id: uuid.UUID, db: Session = Depends(get_db)):
    src = get_or_404(db, Source, source_id, "source")
    try:
        job = create_api_job(db, src, triggered_by="manual")
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    db.commit()
    enqueue_job(job.id)
    return JobOut.model_validate(job)


_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


@router.post("/{source_id}/upload", response_model=JobOut, status_code=202, summary="Upload a CSV / JSON / JSONL file")
def upload(
    source_id: uuid.UUID,
    file: UploadFile = File(...),
    chunk_size: int | None = Form(default=None, ge=10, le=10000),
    db: Session = Depends(get_db),
):
    """Streams the file to disk (never held in memory) and queues a background job."""
    settings = get_settings()
    src = get_or_404(db, Source, source_id, "source")
    if src.kind != "file":
        raise HTTPException(400, "uploads are only accepted for file sources")
    name = _SAFE.sub("_", Path(file.filename or "upload").name) or "upload"
    try:
        fmt = detect_format(name)
    except UnsupportedFormat as e:
        raise HTTPException(415, str(e)) from None

    dest_dir = Path(settings.upload_dir) / uuid.uuid4().hex
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / name
    size = 0
    try:
        with open(dest, "wb") as out:
            while block := file.file.read(1024 * 1024):
                size += len(block)
                if size > settings.max_upload_bytes:
                    raise HTTPException(413, f"file exceeds the {settings.max_upload_bytes // 1024**2} MiB limit")
                out.write(block)
        if size == 0:
            raise HTTPException(400, "file is empty")
    except Exception:
        shutil.rmtree(dest_dir, ignore_errors=True)
        raise
    job = create_file_job(db, src, str(dest), name, fmt, size, chunk_size)
    db.commit()
    enqueue_job(job.id)
    return JobOut.model_validate(job)
