// Mirrors backend/app/schemas.py. Keep in sync with docs/openapi.json.

export type JobStatus = "queued" | "running" | "completed" | "retry_scheduled" | "dead" | "cancelled";

export interface Page<T> {
  items: T[];
  total: number;
  page: number;
  size: number;
}

export interface MappingRule {
  target_field: string;
  source_path: string | null;
  default: unknown;
  transforms: string[];
}

export interface FuzzyConfig {
  fields: string[];
  threshold: number;
  block_on: string[];
  prefix_len?: number;
}

export interface DedupeConfig {
  exact_keys: string[];
  fuzzy: FuzzyConfig | null;
  merge_prefer: "incoming" | "existing";
}

export interface Pagination {
  type: "none" | "page" | "offset" | "cursor" | "link_header";
  page_size: number;
  size_param: string;
  page_param: string;
  start_page: number;
  offset_param: string;
  limit_param: string;
  cursor_param: string;
  next_cursor_path: string;
  max_pages: number;
}

export interface RateLimit {
  requests_per_second: number | null;
  max_retries: number;
  backoff_base_seconds: number;
  backoff_max_seconds: number;
  respect_retry_after: boolean;
}

export interface ApiConfig {
  url: string;
  method: "GET" | "POST";
  headers: Record<string, string>;
  query_params: Record<string, string>;
  body: Record<string, unknown> | null;
  records_path: string | null;
  pagination: Pagination;
  rate_limit: RateLimit;
  timeout_seconds: number;
}

export type DuplicatePolicy = "skip" | "merge" | "overwrite";

export interface SourceBody {
  name: string;
  kind: "file" | "api";
  description: string;
  auto_map_same_name: boolean;
  duplicate_policy: DuplicatePolicy;
  dedupe: DedupeConfig;
  api_config: ApiConfig | null;
  schedule_enabled: boolean;
  schedule_cron: string | null;
  schedule_interval_seconds: number | null;
  mapping_rules: MappingRule[];
}

export interface Source extends SourceBody {
  id: string;
  next_run_at: string | null;
  last_run_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface Job {
  id: string;
  source_id: string;
  source_name: string | null;
  kind: "file_ingest" | "api_ingest" | "reprocess_rejected";
  status: JobStatus;
  triggered_by: string;
  original_filename: string | null;
  file_format: string | null;
  file_size: number | null;
  chunk_size: number;
  total_records: number | null;
  processed_count: number;
  created_count: number;
  updated_count: number;
  skipped_count: number;
  rejected_count: number;
  failed_count: number;
  chunks_done: number;
  chunks_total: number | null;
  progress: number | null;
  attempt: number;
  max_retries: number;
  next_retry_at: string | null;
  last_error: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  open_failures: number;
}

export type FailureStatus = "open" | "resolved" | "dead";

export interface Failure {
  id: string;
  job_id: string;
  source_id: string | null;
  record_ref: string;
  record_id: string | null;
  stage: string;
  error_type: string;
  message: string;
  payload: unknown;
  status: FailureStatus;
  attempts: number;
  max_attempts: number;
  next_retry_at: string | null;
  created_at: string;
  resolved_at: string | null;
}

export interface Rejected {
  id: string;
  job_id: string;
  source_id: string;
  row_number: number;
  raw: Record<string, unknown>;
  errors: { field: string; code: string; message: string }[];
  status: "pending" | "reprocessed" | "discarded";
  reprocess_count: number;
  created_at: string;
}

export interface DeadLetter {
  jobs: Job[];
  failures: Failure[];
  total_jobs: number;
  total_failures: number;
}

export interface Stats {
  records: number;
  jobs_by_status: Record<string, number>;
  open_failures: number;
  dead_failures: number;
  pending_rejected: number;
  pending_index: number;
}

export interface SchemaField {
  name: string;
  type: string;
  required: boolean;
  description: string;
  filterable: boolean;
  sortable: boolean;
  facet: boolean;
  fulltext: boolean;
  computed: boolean;
}

export interface CanonicalSchema {
  name: string;
  version: number;
  description: string;
  fields: SchemaField[];
  mappable_fields: string[];
}

export interface ActionResult {
  message: string;
  job_ids: string[];
  count: number;
}

export interface AuditEvent {
  id: number;
  record_id: string;
  action: string;
  details: Record<string, unknown>;
  created_at: string;
}

// ------------------------------------------------------------------ search
export type FilterOp = "eq" | "in" | "range" | "exists";

export interface SearchFilter {
  field: string;
  op: FilterOp;
  value?: unknown;
  gte?: unknown;
  lte?: unknown;
  gt?: unknown;
  lt?: unknown;
}

export interface SearchRequest {
  q?: string;
  filters: SearchFilter[];
  sort: { field: string; order: "asc" | "desc" }[];
  page: number;
  size: number;
  facets: boolean;
}

export interface SearchHit {
  id: string;
  score: number | null;
  record: Record<string, unknown>;
  highlight: Record<string, string[]>;
}

export interface SearchResponse {
  total: number;
  page: number;
  size: number;
  pages: number;
  took_ms: number | null;
  hits: SearchHit[];
  facets: Record<string, { value: string | number; count: number }[]>;
}

export interface RecordDetail {
  id: string;
  source_id: string | null;
  canonical: Record<string, unknown>;
  version: number;
  index_state: string;
  created_at: string;
  updated_at: string;
  audit: { action: string; job_id: string; details: Record<string, unknown>; at: string }[];
}
