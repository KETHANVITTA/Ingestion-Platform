"""API request / response models (these generate the OpenAPI spec)."""

import uuid
from datetime import datetime
from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field

from app.connectors.rest import ApiConfig
from app.pipeline.dedupe import DedupeConfig

T = TypeVar("T")
MASK = "********"


class Page(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int
    size: int


class MappingRuleIn(BaseModel):
    target_field: str = Field(description="Canonical field name (see GET /api/schema)")
    source_path: str | None = Field(
        default=None, description="Dot path into the source record, e.g. 'pricing.amount'. Omit for a constant."
    )
    default: Any | None = Field(
        default=None, description="Used when the source value is missing/empty (or as the constant)"
    )
    transforms: list[str] = Field(
        default_factory=list, description="trim | collapse_whitespace | lower | upper | title"
    )


class SourceIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    kind: Literal["file", "api"] = "file"
    description: str = ""
    auto_map_same_name: bool = Field(
        default=True, description="Pass through source fields that already have a canonical name"
    )
    duplicate_policy: Literal["skip", "merge", "overwrite"] = "skip"
    dedupe: DedupeConfig = Field(default_factory=DedupeConfig)
    api_config: ApiConfig | None = None
    schedule_enabled: bool = False
    schedule_cron: str | None = Field(default=None, description="5-field cron expression (UTC)")
    schedule_interval_seconds: int | None = Field(default=None, ge=10)
    mapping_rules: list[MappingRuleIn] = Field(default_factory=list)


class SourceOut(BaseModel):
    id: uuid.UUID
    name: str
    kind: str
    description: str
    auto_map_same_name: bool
    duplicate_policy: str
    dedupe: DedupeConfig
    api_config: dict[str, Any] | None
    schedule_enabled: bool
    schedule_cron: str | None
    schedule_interval_seconds: int | None
    next_run_at: datetime | None
    last_run_at: datetime | None
    mapping_rules: list[MappingRuleIn]
    created_at: datetime
    updated_at: datetime


class JobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    source_id: uuid.UUID
    source_name: str | None = None
    kind: str
    status: str
    triggered_by: str
    original_filename: str | None
    file_format: str | None
    file_size: int | None
    chunk_size: int
    total_records: int | None
    processed_count: int
    created_count: int
    updated_count: int
    skipped_count: int
    rejected_count: int
    failed_count: int
    chunks_done: int
    chunks_total: int | None = None
    progress: float | None = Field(default=None, description="0-100, null when the total is unknown (API sources)")
    attempt: int
    max_retries: int
    next_retry_at: datetime | None
    last_error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    open_failures: int = 0


class FailureOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    job_id: uuid.UUID
    source_id: uuid.UUID | None
    record_ref: str
    record_id: uuid.UUID | None
    stage: str
    error_type: str
    message: str
    payload: Any | None
    status: str
    attempts: int
    max_attempts: int
    next_retry_at: datetime | None
    created_at: datetime
    resolved_at: datetime | None


class RejectedOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    job_id: uuid.UUID
    source_id: uuid.UUID
    row_number: int
    raw: Any
    errors: list[dict[str, str]]
    status: str
    reprocess_count: int
    created_at: datetime


class RejectedPatch(BaseModel):
    raw: dict[str, Any] = Field(description="Corrected source record")


class IdList(BaseModel):
    ids: list[uuid.UUID] = Field(default_factory=list)
    job_id: uuid.UUID | None = Field(default=None, description="Alternative to ids: every eligible item of this job")


class ActionResult(BaseModel):
    message: str
    job_ids: list[uuid.UUID] = Field(default_factory=list)
    count: int = 0


class DeadLetter(BaseModel):
    jobs: list[JobOut]
    failures: list[FailureOut]
    total_jobs: int
    total_failures: int


class Stats(BaseModel):
    records: int
    jobs_by_status: dict[str, int]
    open_failures: int
    dead_failures: int
    pending_rejected: int
    pending_index: int


class SchemaFieldOut(BaseModel):
    name: str
    type: str
    required: bool
    description: str
    filterable: bool
    sortable: bool
    facet: bool
    fulltext: bool
    computed: bool


class SchemaOut(BaseModel):
    name: str
    version: int
    description: str
    fields: list[SchemaFieldOut]
    mappable_fields: list[str]


class RecordOut(BaseModel):
    id: uuid.UUID
    source_id: uuid.UUID | None
    canonical: dict[str, Any]
    version: int
    index_state: str
    created_at: datetime
    updated_at: datetime
    audit: list[dict[str, Any]] = Field(default_factory=list)
