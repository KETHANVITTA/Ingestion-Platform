import type { ApiConfig, DuplicatePolicy, Pagination, Source, SourceBody } from "./types";

export interface KV {
  key: string;
  value: string;
}
export interface RuleDraft {
  id: number;
  target: string;
  source: string;
  default: string;
  transforms: string[];
}

export interface SourceDraft {
  name: string;
  kind: "file" | "api";
  description: string;
  autoMap: boolean;
  policy: DuplicatePolicy;
  mergePrefer: "incoming" | "existing";
  exactKeys: string[];
  fuzzyOn: boolean;
  fuzzyFields: string[];
  fuzzyThreshold: string;
  blockOn: string[];
  rules: RuleDraft[];
  url: string;
  method: "GET" | "POST";
  headers: KV[];
  params: KV[];
  recordsPath: string;
  pagType: Pagination["type"];
  pageSize: string;
  sizeParam: string;
  pageParam: string;
  offsetParam: string;
  limitParam: string;
  cursorParam: string;
  nextCursorPath: string;
  rps: string;
  maxRetries: string;
  backoffBase: string;
  timeout: string;
  scheduleEnabled: boolean;
  scheduleMode: "interval" | "cron";
  intervalSeconds: string;
  cron: string;
}

let ruleSeq = 1;
export const newRule = (p: Partial<RuleDraft> = {}): RuleDraft => ({
  id: ruleSeq++,
  target: "",
  source: "",
  default: "",
  transforms: [],
  ...p,
});

export const emptyDraft = (kind: "file" | "api" = "file"): SourceDraft => ({
  name: "",
  kind,
  description: "",
  autoMap: true,
  policy: "skip",
  mergePrefer: "incoming",
  exactKeys: ["sku"],
  fuzzyOn: false,
  fuzzyFields: ["name"],
  fuzzyThreshold: "90",
  blockOn: ["brand"],
  rules: [newRule()],
  url: "",
  method: "GET",
  headers: [],
  params: [],
  recordsPath: "",
  pagType: "none",
  pageSize: "100",
  sizeParam: "per_page",
  pageParam: "page",
  offsetParam: "offset",
  limitParam: "limit",
  cursorParam: "cursor",
  nextCursorPath: "next_cursor",
  rps: "",
  maxRetries: "5",
  backoffBase: "1",
  timeout: "30",
  scheduleEnabled: false,
  scheduleMode: "interval",
  intervalSeconds: "3600",
  cron: "0 * * * *",
});

const kvToObj = (xs: KV[]): Record<string, string> =>
  Object.fromEntries(xs.filter((x) => x.key.trim()).map((x) => [x.key.trim(), x.value]));
const objToKv = (o: Record<string, string> | undefined): KV[] =>
  Object.entries(o ?? {}).map(([key, value]) => ({ key, value }));

export function fromSource(s: Source): SourceDraft {
  const d = emptyDraft(s.kind);
  const a = s.api_config;
  return {
    ...d,
    name: s.name,
    description: s.description,
    autoMap: s.auto_map_same_name,
    policy: s.duplicate_policy,
    mergePrefer: s.dedupe.merge_prefer,
    exactKeys: s.dedupe.exact_keys,
    fuzzyOn: !!s.dedupe.fuzzy,
    fuzzyFields: s.dedupe.fuzzy?.fields ?? d.fuzzyFields,
    fuzzyThreshold: String(s.dedupe.fuzzy?.threshold ?? 90),
    blockOn: s.dedupe.fuzzy?.block_on ?? [],
    rules: s.mapping_rules.map((r) =>
      newRule({
        target: r.target_field,
        source: r.source_path ?? "",
        default: r.default == null ? "" : String(r.default),
        transforms: r.transforms,
      }),
    ),
    ...(a
      ? {
          url: a.url,
          method: a.method,
          headers: objToKv(a.headers),
          params: objToKv(a.query_params),
          recordsPath: a.records_path ?? "",
          pagType: a.pagination.type,
          pageSize: String(a.pagination.page_size),
          sizeParam: a.pagination.size_param,
          pageParam: a.pagination.page_param,
          offsetParam: a.pagination.offset_param,
          limitParam: a.pagination.limit_param,
          cursorParam: a.pagination.cursor_param,
          nextCursorPath: a.pagination.next_cursor_path,
          rps: a.rate_limit.requests_per_second == null ? "" : String(a.rate_limit.requests_per_second),
          maxRetries: String(a.rate_limit.max_retries),
          backoffBase: String(a.rate_limit.backoff_base_seconds),
          timeout: String(a.timeout_seconds),
        }
      : {}),
    scheduleEnabled: s.schedule_enabled,
    scheduleMode: s.schedule_cron ? "cron" : "interval",
    intervalSeconds: String(s.schedule_interval_seconds ?? 3600),
    cron: s.schedule_cron ?? "0 * * * *",
  };
}

const n = (s: string, fallback: number): number => (s.trim() !== "" && Number.isFinite(Number(s)) ? Number(s) : fallback);

export function toBody(d: SourceDraft): SourceBody {
  const api: ApiConfig | null =
    d.kind === "api"
      ? {
          url: d.url.trim(),
          method: d.method,
          headers: kvToObj(d.headers),
          query_params: kvToObj(d.params),
          body: null,
          records_path: d.recordsPath.trim() || null,
          pagination: {
            type: d.pagType,
            page_size: n(d.pageSize, 100),
            size_param: d.sizeParam,
            page_param: d.pageParam,
            start_page: 1,
            offset_param: d.offsetParam,
            limit_param: d.limitParam,
            cursor_param: d.cursorParam,
            next_cursor_path: d.nextCursorPath,
            max_pages: 10000,
          },
          rate_limit: {
            requests_per_second: d.rps.trim() ? n(d.rps, 1) : null,
            max_retries: n(d.maxRetries, 5),
            backoff_base_seconds: n(d.backoffBase, 1),
            backoff_max_seconds: 60,
            respect_retry_after: true,
          },
          timeout_seconds: n(d.timeout, 30),
        }
      : null;
  const scheduled = d.kind === "api" && d.scheduleEnabled;
  return {
    name: d.name.trim(),
    kind: d.kind,
    description: d.description,
    auto_map_same_name: d.autoMap,
    duplicate_policy: d.policy,
    dedupe: {
      exact_keys: d.exactKeys,
      fuzzy: d.fuzzyOn
        ? { fields: d.fuzzyFields, threshold: n(d.fuzzyThreshold, 90), block_on: d.blockOn }
        : null,
      merge_prefer: d.mergePrefer,
    },
    api_config: api,
    schedule_enabled: scheduled,
    schedule_cron: scheduled && d.scheduleMode === "cron" ? d.cron.trim() : null,
    schedule_interval_seconds: scheduled && d.scheduleMode === "interval" ? n(d.intervalSeconds, 3600) : null,
    mapping_rules: d.rules
      .filter((r) => r.target)
      .map((r) => ({
        target_field: r.target,
        source_path: r.source.trim() || null,
        default: r.default === "" ? null : r.default,
        transforms: r.transforms,
      })),
  };
}

/** Client-side checks so the obvious mistakes are caught before the round trip. The server re-validates. */
export function validateDraft(d: SourceDraft): string[] {
  const errs: string[] = [];
  if (!d.name.trim()) errs.push("Give the source a name.");
  if (d.kind === "api" && !/^https?:\/\//.test(d.url.trim())) errs.push("The API URL must start with http:// or https://.");
  if (d.exactKeys.length === 0 && !d.fuzzyOn) errs.push("Choose at least one matching key, or turn on fuzzy matching, so duplicates can be detected.");
  if (d.fuzzyOn && d.fuzzyFields.length === 0) errs.push("Choose at least one field to compare for fuzzy matching.");
  const t = Number(d.fuzzyThreshold);
  if (d.fuzzyOn && !(t >= 0 && t <= 100)) errs.push("The fuzzy threshold must be between 0 and 100.");
  const targets = d.rules.filter((r) => r.target).map((r) => r.target);
  const dup = targets.find((t2, i) => targets.indexOf(t2) !== i);
  if (dup) errs.push(`"${dup}" is mapped twice.`);
  for (const r of d.rules)
    if (r.target && !r.source.trim() && r.default === "") errs.push(`Mapping for "${r.target}" needs a source field or a default value.`);
  if (d.kind === "api" && d.scheduleEnabled) {
    if (d.scheduleMode === "interval" && !(Number(d.intervalSeconds) >= 10)) errs.push("The schedule interval must be at least 10 seconds.");
    if (d.scheduleMode === "cron" && d.cron.trim().split(/\s+/).length !== 5) errs.push("A cron schedule needs five fields, for example 0 * * * *.");
  }
  return errs;
}
