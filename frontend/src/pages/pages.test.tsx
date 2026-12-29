import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ToastProvider } from "../components/Toast";
import type { Job } from "../types";
import FailuresPage from "./FailuresPage";
import JobDetailPage from "./JobDetailPage";
import JobsPage from "./JobsPage";
import SearchPage from "./SearchPage";
import UploadPage from "./UploadPage";

afterEach(() => vi.restoreAllMocks());

const baseJob: Job = {
  id: "11111111-1111-1111-1111-111111111111", source_id: "s1", source_name: "Supplier A", kind: "file_ingest", status: "completed",
  triggered_by: "upload", original_filename: "supplier_a.csv", file_format: "csv", file_size: 2048, chunk_size: 25, total_records: 94,
  processed_count: 94, created_count: 81, updated_count: 0, skipped_count: 5, rejected_count: 8, failed_count: 0, chunks_done: 4, chunks_total: 4,
  progress: 100, attempt: 0, max_retries: 3, next_retry_at: null, last_error: null, created_at: "2026-01-01T00:00:00Z",
  started_at: "2026-01-01T00:00:01Z", finished_at: "2026-01-01T00:00:05Z", open_failures: 0,
};

type Routes = Record<string, unknown | ((url: string, init?: RequestInit) => unknown)>;
function mockApi(routes: Routes) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = String(input);
    const key = Object.keys(routes).find((k) => url.startsWith(k));
    if (!key) return new Response(JSON.stringify({ detail: `unmocked ${url}` }), { status: 500 });
    const v = routes[key];
    const body = typeof v === "function" ? (v as (u: string, i?: RequestInit) => unknown)(url, init) : v;
    return new Response(JSON.stringify(body), { status: 200 });
  });
}

const renderAt = (path: string, ui: React.ReactNode, route = path) =>
  render(
    <MemoryRouter initialEntries={[path]}>
      <ToastProvider>
        <Routes><Route path={route} element={ui} /></Routes>
      </ToastProvider>
    </MemoryRouter>,
  );

describe("JobsPage", () => {
  it("lists jobs with status, source and an outcome ribbon", async () => {
    mockApi({ "/api/jobs": { items: [baseJob, { ...baseJob, id: "2", status: "dead", original_filename: "b.csv", attempt: 3 }], total: 2, page: 1, size: 25 } });
    renderAt("/jobs", <JobsPage />);
    const rows = await screen.findAllByTestId("job-row");
    expect(rows).toHaveLength(2);
    expect(within(rows[0]).getByText("supplier_a.csv")).toBeInTheDocument();
    expect(within(rows[0]).getByTestId("ribbon")).toBeInTheDocument();
    expect(within(rows[1]).getByTestId("status-pill")).toHaveTextContent("dead");
    expect(within(rows[1]).getByText("attempt 4 of 4")).toBeInTheDocument();
  });

  it("shows an empty state", async () => {
    mockApi({ "/api/jobs": { items: [], total: 0, page: 1, size: 25 } });
    renderAt("/jobs", <JobsPage />);
    expect(await screen.findByText("No jobs yet")).toBeInTheDocument();
  });
});

describe("JobDetailPage", () => {
  const detail = (job: Job) => ({
    [`/api/jobs/${job.id}`]: job,
    "/api/failures": { items: [], total: 0, page: 1, size: 25 },
    "/api/rejected": { items: [], total: 0, page: 1, size: 25 },
  });

  it("offers retry for a dead job and calls the retry endpoint", async () => {
    const dead = { ...baseJob, status: "dead" as const, last_error: "RuntimeError: boom", attempt: 3 };
    const spy = mockApi({ ...detail(dead), [`/api/jobs/${dead.id}/retry`]: { ...dead, status: "queued" } });
    renderAt(`/jobs/${dead.id}`, <JobDetailPage />, "/jobs/:id");
    expect(await screen.findByText(/Gave up after exhausting retries/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Retry job" }));
    await waitFor(() => expect(spy.mock.calls.some(([u, i]) => String(u).endsWith("/retry") && (i as RequestInit)?.method === "POST")).toBe(true));
  });

  it("shows progress and a cancel button while running, but no retry", async () => {
    const running = { ...baseJob, status: "running" as const, processed_count: 50, progress: 53.2, finished_at: null };
    mockApi(detail(running));
    renderAt(`/jobs/${running.id}`, <JobDetailPage />, "/jobs/:id");
    expect(await screen.findByTestId("progress")).toHaveTextContent("50 of 94 records (53.2%)");
    expect(screen.getByRole("button", { name: "Cancel" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Retry job" })).toBeNull();
  });

  it("offers to retry failed records", async () => {
    mockApi(detail({ ...baseJob, open_failures: 2 }));
    renderAt(`/jobs/${baseJob.id}`, <JobDetailPage />, "/jobs/:id");
    expect(await screen.findByRole("button", { name: "Retry 2 failed records" })).toBeInTheDocument();
  });
});

describe("FailuresPage", () => {
  const stats = { records: 1, jobs_by_status: { dead: 1 }, open_failures: 1, dead_failures: 0, pending_rejected: 1, pending_index: 0 };
  const failure = { id: "f1", job_id: baseJob.id, source_id: "s1", record_ref: "row:2", record_id: null, stage: "transform", error_type: "ValueError", message: "transient bug", payload: null, status: "open", attempts: 1, max_attempts: 4, next_retry_at: "2030-01-01T00:00:00Z", created_at: "2026-01-01T00:00:00Z", resolved_at: null };

  it("lists failures with stage, error and attempts, and retries a selection", async () => {
    const spy = mockApi({
      "/api/stats": stats,
      "/api/failures/retry": { message: "retrying 1 failures", job_ids: [], count: 1 },
      "/api/failures": { items: [failure], total: 1, page: 1, size: 25 },
    });
    renderAt("/failures", <FailuresPage />);
    const row = await screen.findByTestId("failure-row");
    expect(within(row).getByText("transform")).toBeInTheDocument();
    expect(within(row).getByText("1/4")).toBeInTheDocument();
    await userEvent.click(within(row).getByRole("checkbox"));
    await userEvent.click(screen.getByRole("button", { name: "Retry selected (1)" }));
    await waitFor(() => {
      const call = spy.mock.calls.find(([u]) => String(u) === "/api/failures/retry");
      expect(JSON.parse(String((call?.[1] as RequestInit).body))).toEqual({ ids: ["f1"] });
    });
  });

  it("shows rejected records with their validation errors", async () => {
    mockApi({
      "/api/stats": stats,
      "/api/rejected": { items: [{ id: "r1", job_id: baseJob.id, source_id: "s1", row_number: 7, raw: { Price: "free" }, errors: [{ field: "price", code: "type", message: "'free' is not a number" }], status: "pending", reprocess_count: 0, created_at: "2026-01-01T00:00:00Z" }], total: 1, page: 1, size: 25 },
    });
    renderAt("/failures?tab=rejected", <FailuresPage />, "/failures");
    const row = await screen.findByTestId("rejected-row");
    expect(within(row).getByText(/'free' is not a number/)).toBeInTheDocument();
    expect(within(row).getByRole("button", { name: "Fix…" })).toBeInTheDocument();
  });

  it("shows dead jobs in the dead-letter tab with a retry action", async () => {
    mockApi({
      "/api/stats": stats,
      "/api/dead-letter": { jobs: [{ ...baseJob, status: "dead", last_error: "ConnectionError: x" }], failures: [], total_jobs: 1, total_failures: 0 },
    });
    renderAt("/failures?tab=dead", <FailuresPage />, "/failures");
    const row = await screen.findByTestId("dead-job");
    expect(within(row).getByRole("button", { name: "Retry job" })).toBeInTheDocument();
    expect(within(row).getByText("ConnectionError: x")).toBeInTheDocument();
  });
});

describe("UploadPage", () => {
  it("asks for a file source first when there is none", async () => {
    mockApi({ "/api/sources": [] });
    renderAt("/upload", <UploadPage />);
    expect(await screen.findByText("No file source yet")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Create a file source" })).toHaveAttribute("href", "/sources/new");
  });

  it("rejects unsupported file types client-side", async () => {
    mockApi({ "/api/sources": [{ id: "s1", name: "A", kind: "file", duplicate_policy: "skip", dedupe: { exact_keys: [], fuzzy: null, merge_prefer: "incoming" }, mapping_rules: [] }] });
    renderAt("/upload", <UploadPage />);
    const input = await screen.findByTestId("file-input");
    await userEvent.upload(input, new File(["x"], "data.xls"), { applyAccept: false });
    expect(await screen.findByRole("alert")).toHaveTextContent("Only .csv, .xlsx, .json and .jsonl");
    expect(screen.getByRole("button", { name: "Upload and process" })).toBeDisabled();
  });

  it("enables upload once a valid file is chosen", async () => {
    mockApi({ "/api/sources": [{ id: "s1", name: "A", kind: "file", duplicate_policy: "skip", dedupe: { exact_keys: [], fuzzy: null, merge_prefer: "incoming" }, mapping_rules: [] }] });
    renderAt("/upload", <UploadPage />);
    await userEvent.upload(await screen.findByTestId("file-input"), new File(["a,b\n1,2"], "data.csv"));
    expect(screen.getByRole("button", { name: "Upload and process" })).toBeEnabled();
  });
});

describe("SearchPage", () => {
  const hit = { id: "h1", score: 1, record: { sku: "ACM-EL-101", name: "Acme Wireless Mouse 300", brand: "Acme", category: "electronics", price: 19.99, rating: 4.5, in_stock: true, tags: ["office"] }, highlight: { name: ["Acme ⟦Wireless⟧ ⟦Mouse⟧ 300"] } };
  const resp = { total: 1, page: 1, size: 20, pages: 1, took_ms: 4, hits: [hit], facets: { brand: [{ value: "Acme", count: 1 }], category: [{ value: "electronics", count: 1 }] } };

  it("renders hits with highlighted terms, USD prices and facets", async () => {
    mockApi({ "/api/search": resp });
    renderAt("/", <SearchPage />);
    const row = await screen.findByTestId("hit");
    expect(within(row).getByText("$19.99")).toBeInTheDocument();
    expect([...row.querySelectorAll("mark")].map((m) => m.textContent)).toEqual(["Wireless", "Mouse"]);
    expect(screen.getByTestId("result-count")).toHaveTextContent("1 product");
    expect(screen.getByRole("checkbox", { name: /Acme/ })).toBeInTheDocument();
  });

  it("sends the chosen facet as a multi-value filter and restarts at page 1", async () => {
    const spy = mockApi({ "/api/search": resp });
    renderAt("/", <SearchPage />);
    await userEvent.click(await screen.findByRole("checkbox", { name: /Acme/ }));
    await waitFor(() => {
      const bodies = spy.mock.calls.filter(([u]) => String(u) === "/api/search").map(([, i]) => JSON.parse(String((i as RequestInit).body)));
      expect(bodies.at(-1).filters).toEqual([{ field: "brand", op: "in", value: ["Acme"] }]);
      expect(bodies.at(-1).page).toBe(1);
    });
  });

  it("explains an empty result", async () => {
    mockApi({ "/api/search": { ...resp, total: 0, hits: [], facets: {} } });
    renderAt("/", <SearchPage />);
    expect(await screen.findByText("No products match")).toBeInTheDocument();
  });
});
