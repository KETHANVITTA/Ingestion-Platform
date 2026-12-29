import type {
  ActionResult,
  AuditEvent,
  CanonicalSchema,
  DeadLetter,
  Failure,
  Job,
  Page,
  RecordDetail,
  Rejected,
  SearchRequest,
  SearchResponse,
  Source,
  SourceBody,
  Stats,
} from "./types";

export class ApiError extends Error {
  status: number;
  details: string[];
  constructor(status: number, details: string[]) {
    super(details[0] ?? `Request failed (${status})`);
    this.status = status;
    this.details = details;
  }
}

/** FastAPI returns `detail` as a string, a list of strings, or a list of pydantic error objects. */
export function parseErrorDetail(body: unknown, status: number): string[] {
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (typeof detail === "string") return [detail];
  if (Array.isArray(detail)) {
    return detail.map((d) => {
      if (typeof d === "string") return d;
      const e = d as { loc?: unknown[]; msg?: string };
      const where = (e.loc ?? []).filter((p) => p !== "body").join(".");
      return where ? `${where}: ${e.msg ?? "invalid"}` : (e.msg ?? "invalid");
    });
  }
  return [`Request failed (${status})`];
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body && !(init.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  let res: Response;
  try {
    res = await fetch(path, { ...init, headers });
  } catch {
    throw new ApiError(0, ["Cannot reach the server. Check that the backend is running."]);
  }
  if (res.status === 204) return undefined as T;
  const body = await res.json().catch(() => null);
  if (!res.ok) throw new ApiError(res.status, parseErrorDetail(body, res.status));
  return body as T;
}

const json = (method: string, body?: unknown): RequestInit => ({
  method,
  body: body === undefined ? undefined : JSON.stringify(body),
});

function qs(params: Record<string, string | number | undefined | null>): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== "") p.set(k, String(v));
  const s = p.toString();
  return s ? `?${s}` : "";
}

export const api = {
  schema: () => request<CanonicalSchema>("/api/schema"),
  stats: () => request<Stats>("/api/stats"),
  ready: () => request<Record<string, string>>("/health/ready"),

  sources: {
    list: () => request<Source[]>("/api/sources"),
    get: (id: string) => request<Source>(`/api/sources/${id}`),
    create: (b: SourceBody) => request<Source>("/api/sources", json("POST", b)),
    update: (id: string, b: SourceBody) => request<Source>(`/api/sources/${id}`, json("PUT", b)),
    remove: (id: string) => request<void>(`/api/sources/${id}`, { method: "DELETE" }),
    run: (id: string) => request<Job>(`/api/sources/${id}/run`, { method: "POST" }),
  },

  jobs: {
    list: (p: { status?: string; page?: number; size?: number } = {}) =>
      request<Page<Job>>(`/api/jobs${qs(p)}`),
    get: (id: string) => request<Job>(`/api/jobs/${id}`),
    retry: (id: string) => request<Job>(`/api/jobs/${id}/retry`, { method: "POST" }),
    cancel: (id: string) => request<Job>(`/api/jobs/${id}/cancel`, { method: "POST" }),
    retryFailures: (id: string) => request<ActionResult>(`/api/jobs/${id}/retry-failures`, { method: "POST" }),
    audit: (id: string, p: { action?: string; page?: number; size?: number } = {}) =>
      request<Page<AuditEvent>>(`/api/jobs/${id}/audit${qs(p)}`),
  },

  failures: {
    list: (p: { job_id?: string; status?: string; stage?: string; page?: number; size?: number } = {}) =>
      request<Page<Failure>>(`/api/failures${qs(p)}`),
    retry: (b: { ids?: string[]; job_id?: string }) =>
      request<ActionResult>("/api/failures/retry", json("POST", b)),
    deadLetter: () => request<DeadLetter>("/api/dead-letter"),
  },

  rejected: {
    list: (p: { job_id?: string; status?: string; page?: number; size?: number } = {}) =>
      request<Page<Rejected>>(`/api/rejected${qs(p)}`),
    edit: (id: string, raw: Record<string, unknown>) =>
      request<Rejected>(`/api/rejected/${id}`, json("PATCH", { raw })),
    reprocess: (b: { ids?: string[]; job_id?: string }) =>
      request<ActionResult>("/api/rejected/reprocess", json("POST", b)),
    discard: (ids: string[]) => request<ActionResult>("/api/rejected/discard", json("POST", { ids })),
  },

  search: (req: SearchRequest) => request<SearchResponse>("/api/search", json("POST", req)),
  record: (id: string) => request<RecordDetail>(`/api/records/${id}`),
};

/** Upload with progress events (fetch cannot report upload progress). */
export function uploadFile(
  sourceId: string,
  file: File,
  chunkSize: number | null,
  onProgress: (pct: number) => void,
): Promise<Job> {
  return new Promise((resolve, reject) => {
    const form = new FormData();
    form.append("file", file);
    if (chunkSize) form.append("chunk_size", String(chunkSize));
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `/api/sources/${sourceId}/upload`);
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(Math.round((e.loaded / e.total) * 100));
    xhr.onerror = () => reject(new ApiError(0, ["Upload failed: cannot reach the server."]));
    xhr.onload = () => {
      let body: unknown = null;
      try {
        body = JSON.parse(xhr.responseText);
      } catch {
        /* non-JSON error page */
      }
      if (xhr.status >= 200 && xhr.status < 300) resolve(body as Job);
      else reject(new ApiError(xhr.status, parseErrorDetail(body, xhr.status)));
    };
    xhr.send(form);
  });
}
