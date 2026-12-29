"""PostgreSQL schema (SQLAlchemy 2.0)."""

import uuid
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class SourceKind(StrEnum):
    FILE = "file"
    API = "api"


class JobKind(StrEnum):
    FILE_INGEST = "file_ingest"
    API_INGEST = "api_ingest"
    REPROCESS_REJECTED = "reprocess_rejected"


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    RETRY_SCHEDULED = "retry_scheduled"
    DEAD = "dead"  # retries exhausted -> dead-letter view
    CANCELLED = "cancelled"


ACTIVE_JOB_STATUSES = (JobStatus.QUEUED, JobStatus.RUNNING, JobStatus.RETRY_SCHEDULED)


class FailureStatus(StrEnum):
    OPEN = "open"  # will be retried automatically when next_retry_at is reached
    RESOLVED = "resolved"
    DEAD = "dead"  # max attempts exhausted -> dead-letter view


class RejectedStatus(StrEnum):
    PENDING = "pending"
    REPROCESSED = "reprocessed"
    DISCARDED = "discarded"


class Stage(StrEnum):
    READ = "read"
    FETCH = "fetch"
    MAP = "map"
    VALIDATE = "validate"
    TRANSFORM = "transform"
    DEDUPE = "dedupe"
    PERSIST = "persist"
    INDEX = "index"
    JOB = "job"


class IndexState(StrEnum):
    PENDING = "pending"
    INDEXED = "indexed"
    FAILED = "failed"


class Source(Base):
    __tablename__ = "sources"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    kind: Mapped[str] = mapped_column(String(10), default=SourceKind.FILE.value)
    description: Mapped[str] = mapped_column(Text, default="")
    auto_map_same_name: Mapped[bool] = mapped_column(Boolean, default=True)
    # duplicate handling
    duplicate_policy: Mapped[str] = mapped_column(String(12), default="skip")
    dedupe_config: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    # REST API connector (kind == "api")
    api_config: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    schedule_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    schedule_cron: Mapped[str | None] = mapped_column(String(100), nullable=True)
    schedule_interval_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    mapping_rules: Mapped[list["MappingRule"]] = relationship(
        back_populates="source", cascade="all, delete-orphan", order_by="MappingRule.position"
    )


class MappingRule(Base):
    __tablename__ = "mapping_rules"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    target_field: Mapped[str] = mapped_column(String(80))
    source_path: Mapped[str | None] = mapped_column(String(200), nullable=True)  # dot path; None => constant
    default_value: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    transforms: Mapped[list[str]] = mapped_column(JSONB, default=list)

    source: Mapped[Source] = relationship(back_populates="mapping_rules")


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (Index("ix_jobs_status", "status"), Index("ix_jobs_created", "created_at"))

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(20), default=JobStatus.QUEUED.value)
    triggered_by: Mapped[str] = mapped_column(String(20), default="manual")  # upload | manual | schedule | retry
    file_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    original_filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    file_format: Mapped[str | None] = mapped_column(String(10), nullable=True)  # csv | json | jsonl
    file_size: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    params: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    chunk_size: Mapped[int] = mapped_column(Integer, default=500)

    # progress
    total_records: Mapped[int | None] = mapped_column(BigInteger, nullable=True)  # null => unknown (API)
    processed_count: Mapped[int] = mapped_column(BigInteger, default=0)
    created_count: Mapped[int] = mapped_column(BigInteger, default=0)
    updated_count: Mapped[int] = mapped_column(BigInteger, default=0)  # merged + overwritten
    skipped_count: Mapped[int] = mapped_column(BigInteger, default=0)  # duplicates skipped / unchanged
    rejected_count: Mapped[int] = mapped_column(BigInteger, default=0)
    failed_count: Mapped[int] = mapped_column(BigInteger, default=0)
    chunks_done: Mapped[int] = mapped_column(Integer, default=0)
    checkpoint: Mapped[int] = mapped_column(BigInteger, default=0)  # records fully processed; resume point

    # retries
    attempt: Mapped[int] = mapped_column(Integer, default=0)
    max_retries: Mapped[int] = mapped_column(Integer, default=3)
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    queued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    source: Mapped[Source] = relationship()


class Record(Base):
    """Canonical record: source of truth. OpenSearch is a derived index (see index_state)."""

    __tablename__ = "records"
    __table_args__ = (
        # safety net for concurrent jobs: at most one record per exact key
        Index("uq_records_dedupe_key", "dedupe_key", unique=True, postgresql_where=text("dedupe_key IS NOT NULL")),
        Index("ix_records_block_key", "block_key"),
        Index("ix_records_index_state", "index_state", "updated_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sources.id", ondelete="SET NULL"), nullable=True)
    canonical: Mapped[dict[str, Any]] = mapped_column(JSONB)
    dedupe_key: Mapped[str | None] = mapped_column(String(40), nullable=True)
    block_key: Mapped[str | None] = mapped_column(String(40), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    index_state: Mapped[str] = mapped_column(String(10), default=IndexState.PENDING.value)
    indexed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_job_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    updated_job_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class RejectedRecord(Base):
    __tablename__ = "rejected_records"
    __table_args__ = (Index("ix_rejected_job_status", "job_id", "status"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"))
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"))
    row_number: Mapped[int] = mapped_column(BigInteger)  # 1-based position in the input
    raw: Mapped[Any] = mapped_column(JSONB)
    errors: Mapped[list[dict[str, str]]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(12), default=RejectedStatus.PENDING.value)
    reprocess_count: Mapped[int] = mapped_column(Integer, default=0)
    reprocess_job_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class Failure(Base):
    """Technical processing failure (as opposed to a data-quality rejection)."""

    __tablename__ = "failures"
    __table_args__ = (
        Index("ix_failures_job", "job_id"),
        Index("ix_failures_due", "status", "next_retry_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"))
    source_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    record_ref: Mapped[str] = mapped_column(String(100))  # "row:123", "record:<uuid>", "job"
    record_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)  # for index-stage failures
    stage: Mapped[str] = mapped_column(String(12))
    error_type: Mapped[str] = mapped_column(String(120))
    message: Mapped[str] = mapped_column(Text)
    payload: Mapped[Any | None] = mapped_column(JSONB, nullable=True)  # raw record to replay
    status: Mapped[str] = mapped_column(String(10), default=FailureStatus.OPEN.value)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=4)
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AuditEvent(Base):
    __tablename__ = "audit_events"
    __table_args__ = (Index("ix_audit_job", "job_id"), Index("ix_audit_record", "record_id"))

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    job_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    source_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    record_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    action: Mapped[str] = mapped_column(String(40))  # created | skipped_duplicate | merged | overwritten | ...
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


__all__ = [n for n in dir() if not n.startswith("_")]
