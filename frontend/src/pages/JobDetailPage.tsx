import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../api";
import { FailuresTable, RejectedTable } from "../components/FailureTables";
import { useToast } from "../components/Toast";
import { ErrorNote, OutcomeRibbon, Pager, RibbonLegend, StatusPill, Tabs } from "../components/ui";
import { fmtBytes, fmtDuration, fmtNum, fmtRelative, fmtTime, humanize } from "../format";
import { errorMessage, useAsync } from "../hooks";
import { isActive, jobLabel } from "./JobsPage";

type Tab = "failures" | "rejected" | "outcomes";

function Outcomes({ jobId }: { jobId: string }) {
  const [page, setPage] = useState(1);
  const [action, setAction] = useState("");
  const list = useAsync(() => api.jobs.audit(jobId, { action, page, size: 50 }), [jobId, action, page]);
  return (
    <>
      <div className="row" style={{ marginBottom: ".75rem" }}>
        <div>
          <label htmlFor="oa">Outcome</label>
          <select id="oa" value={action} onChange={(e) => { setAction(e.target.value); setPage(1); }}>
            <option value="">All</option>
            <option value="created">Created</option>
            <option value="merged">Merged</option>
            <option value="overwritten">Overwritten</option>
            <option value="skipped_duplicate">Skipped as duplicate</option>
          </select>
        </div>
      </div>
      <ErrorNote message={list.error} onRetry={list.reload} />
      <div className="table-wrap">
        <table>
          <thead><tr><th>Row</th><th>Outcome</th><th>Record</th><th>Details</th></tr></thead>
          <tbody>
            {list.data?.items.map((e) => (
              <tr key={e.id}>
                <td className="num">{String(e.details.row ?? "")}</td>
                <td>{humanize(e.action)}</td>
                <td className="mono">{e.record_id.slice(0, 8)}</td>
                <td className="mono wrap-anywhere">
                  {e.details.match_type ? `${e.details.match_type} match${e.details.score != null ? ` (${e.details.score})` : ""}` : ""}
                  {Array.isArray(e.details.changed_fields) && e.details.changed_fields.length > 0 ? ` changed: ${(e.details.changed_fields as string[]).join(", ")}` : ""}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {list.data && <Pager page={page} size={50} total={list.data.total} onPage={setPage} />}
    </>
  );
}

export default function JobDetailPage() {
  const { id = "" } = useParams();
  const toast = useToast();
  const [tab, setTab] = useState<Tab>("failures");
  const job = useAsync(() => api.jobs.get(id), [id], { pollMs: 1500, pollWhile: (j) => isActive(j) });
  const j = job.data;

  const act = async (label: string, fn: () => Promise<unknown>) => {
    try {
      await fn();
      toast.success(label);
      job.reload();
    } catch (e) {
      toast.error(errorMessage(e));
    }
  };

  return (
    <>
      <p><Link to="/jobs">← All jobs</Link></p>
      <ErrorNote message={job.error} onRetry={job.reload} />
      {j && (
        <>
          <div className="page-head">
            <div>
              <h1>{jobLabel(j)}</h1>
              <p>
                {j.source_name} · {humanize(j.kind)} · started {fmtTime(j.started_at ?? j.created_at)} · {fmtDuration(j.started_at, j.finished_at)}
              </p>
            </div>
            <div className="actions">
              <StatusPill status={j.status} />
              {(j.status === "queued" || j.status === "running" || j.status === "retry_scheduled") && (
                <button className="btn" onClick={() => act("Cancelling…", () => api.jobs.cancel(j.id))}>Cancel</button>
              )}
              {["dead", "retry_scheduled", "cancelled"].includes(j.status) && (
                <button className="btn btn-primary" onClick={() => act("Job queued again.", () => api.jobs.retry(j.id))}>Retry job</button>
              )}
              {j.open_failures > 0 && (
                <button className="btn" onClick={() => act("Retrying failed records…", () => api.jobs.retryFailures(j.id))}>Retry {j.open_failures} failed {j.open_failures === 1 ? "record" : "records"}</button>
              )}
            </div>
          </div>

          <div className="card">
            <OutcomeRibbon job={j} tall />
            <RibbonLegend job={j} />
            <dl className="kv" style={{ marginTop: "1.1rem" }}>
              <dt>Progress</dt>
              <dd data-testid="progress">
                {fmtNum(j.processed_count)}{j.total_records != null ? ` of ${fmtNum(j.total_records)} records` : " records so far"}
                {j.progress != null && ` (${j.progress}%)`}
              </dd>
              <dt>Chunks</dt>
              <dd>{fmtNum(j.chunks_done)}{j.chunks_total != null && ` of ${fmtNum(j.chunks_total)}`} · {fmtNum(j.chunk_size)} records each</dd>
              {j.file_size != null && (<><dt>File</dt><dd>{j.original_filename} · {fmtBytes(j.file_size)} · {j.file_format}</dd></>)}
              <dt>Attempt</dt>
              <dd>
                {j.attempt + 1} of {j.max_retries + 1}
                {j.status === "retry_scheduled" && ` · retrying ${fmtRelative(j.next_retry_at)}`}
              </dd>
            </dl>
            {j.last_error && (
              <div className={`note ${j.status === "dead" ? "note-bad" : "note-warn"}`} style={{ marginTop: "1rem", marginBottom: 0 }}>
                <span className="wrap-anywhere">
                  {j.status === "dead" ? "Gave up after exhausting retries. " : j.status === "completed" ? "" : "Last error: "}
                  {j.last_error}
                </span>
              </div>
            )}
          </div>

          <Tabs<Tab>
            active={tab}
            onChange={setTab}
            tabs={[
              { id: "failures", label: "Processing failures", count: j.open_failures },
              { id: "rejected", label: "Rejected records", count: j.rejected_count },
              { id: "outcomes", label: "Record outcomes" },
            ]}
          />
          {tab === "failures" && <FailuresTable jobId={j.id} statuses="open,dead,resolved" showJob={false} />}
          {tab === "rejected" && <RejectedTable jobId={j.id} />}
          {tab === "outcomes" && <Outcomes jobId={j.id} />}
        </>
      )}
    </>
  );
}
