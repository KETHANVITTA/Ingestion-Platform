import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { Empty, ErrorNote, OutcomeRibbon, Pager, StatusPill } from "../components/ui";
import { fmtDuration, fmtNum, fmtTime, humanize } from "../format";
import { useAsync } from "../hooks";
import type { Job } from "../types";

export const isActive = (j: Pick<Job, "status">) => ["queued", "running", "retry_scheduled"].includes(j.status);

export function jobLabel(j: Job): string {
  if (j.original_filename) return j.original_filename;
  if (j.kind === "api_ingest") return "API run";
  return humanize(j.kind);
}

export default function JobsPage() {
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const list = useAsync(() => api.jobs.list({ status, page, size: 25 }), [status, page], {
    pollMs: 2000,
    pollWhile: (d) => d.items.some(isActive) || page === 1,
  });
  const items = list.data?.items ?? [];
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Jobs</h1>
          <p>Each upload, API run or reprocessing request is a background job. The bar shows how its records ended up.</p>
        </div>
        <div>
          <label htmlFor="js">Show</label>
          <select id="js" value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }}>
            <option value="">All jobs</option>
            <option value="queued,running,retry_scheduled">In progress</option>
            <option value="completed">Completed</option>
            <option value="dead">Dead letter</option>
            <option value="cancelled">Cancelled</option>
          </select>
        </div>
      </div>
      <ErrorNote message={list.error} onRetry={list.reload} />
      {list.data && items.length === 0 && <Empty title="No jobs yet">Upload a file or run an API source and it will appear here.</Empty>}
      {items.length > 0 && (
        <div className="table-wrap">
          <table>
            <thead>
              <tr><th>Job</th><th>Source</th><th>Status</th><th style={{ minWidth: "13rem" }}>Outcome</th><th className="num">Records</th><th>Started</th><th>Took</th></tr>
            </thead>
            <tbody>
              {items.map((j) => (
                <tr key={j.id} data-testid="job-row">
                  <td>
                    <Link to={`/jobs/${j.id}`}><strong>{jobLabel(j)}</strong></Link>
                    <div className="muted">{humanize(j.triggered_by)}</div>
                  </td>
                  <td>{j.source_name}</td>
                  <td>
                    <StatusPill status={j.status} />
                    {j.attempt > 0 && <div className="muted">attempt {j.attempt + 1} of {j.max_retries + 1}</div>}
                  </td>
                  <td>
                    <OutcomeRibbon job={j} />
                    {j.progress != null && j.status !== "completed" && <div className="muted">{j.progress}%</div>}
                  </td>
                  <td className="num">{fmtNum(j.processed_count)}{j.total_records != null && ` / ${fmtNum(j.total_records)}`}</td>
                  <td>{fmtTime(j.started_at ?? j.created_at)}</td>
                  <td>{fmtDuration(j.started_at, j.finished_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {list.data && <Pager page={page} size={25} total={list.data.total} onPage={setPage} />}
    </>
  );
}
