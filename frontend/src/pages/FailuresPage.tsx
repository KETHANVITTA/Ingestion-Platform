import { Link, useSearchParams } from "react-router-dom";
import { api } from "../api";
import { FailuresTable, RejectedTable } from "../components/FailureTables";
import { useToast } from "../components/Toast";
import { Empty, ErrorNote, StatusPill, Tabs } from "../components/ui";
import { fmtTime } from "../format";
import { errorMessage, useAsync } from "../hooks";
import type { Failure } from "../types";

type Tab = "failures" | "rejected" | "dead";

function DeadLetter() {
  const toast = useToast();
  const dl = useAsync(() => api.failures.deadLetter(), [], { pollMs: 5000 });
  const retryJob = async (id: string) => {
    try {
      await api.jobs.retry(id);
      toast.success("Job queued again. It resumes from its last checkpoint.");
      setTimeout(dl.reload, 800);
    } catch (e) {
      toast.error(errorMessage(e));
    }
  };
  const retryFailure = async (f: Failure) => {
    try {
      toast.success((await api.failures.retry({ ids: [f.id] })).message);
      setTimeout(dl.reload, 800);
    } catch (e) {
      toast.error(errorMessage(e));
    }
  };
  const d = dl.data;
  return (
    <>
      <ErrorNote message={dl.error} onRetry={dl.reload} />
      <p className="muted">Everything here used up its automatic retries. Fix the cause (for example, bring the search cluster back), then retry.</p>
      <h3>Jobs ({d?.total_jobs ?? 0})</h3>
      {d && d.jobs.length === 0 && <Empty title="No dead jobs" />}
      {!!d?.jobs.length && (
        <div className="table-wrap">
          <table>
            <thead><tr><th>Job</th><th>Source</th><th>Gave up</th><th>Progress when it stopped</th><th>Last error</th><th /></tr></thead>
            <tbody>
              {d.jobs.map((j) => (
                <tr key={j.id} data-testid="dead-job">
                  <td><Link to={`/jobs/${j.id}`} className="mono">{j.id.slice(0, 8)}</Link> <StatusPill status={j.status} /></td>
                  <td>{j.source_name}</td>
                  <td>{fmtTime(j.finished_at)} after {j.attempt} {j.attempt === 1 ? "retry" : "retries"}</td>
                  <td className="num">{j.processed_count.toLocaleString()}{j.total_records ? ` of ${j.total_records.toLocaleString()}` : ""}</td>
                  <td className="clip" title={j.last_error ?? ""}>{j.last_error}</td>
                  <td><button className="btn btn-sm" onClick={() => retryJob(j.id)}>Retry job</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <h3>Records ({d?.total_failures ?? 0})</h3>
      {d && d.failures.length === 0 && <Empty title="No dead records" />}
      {!!d?.failures.length && (
        <div className="table-wrap">
          <table>
            <thead><tr><th>When</th><th>Job</th><th>Record</th><th>Stage</th><th>Error</th><th /></tr></thead>
            <tbody>
              {d.failures.map((f) => (
                <tr key={f.id} data-testid="dead-failure">
                  <td>{fmtTime(f.created_at)}</td>
                  <td><Link to={`/jobs/${f.job_id}`} className="mono">{f.job_id.slice(0, 8)}</Link></td>
                  <td className="mono">{f.record_ref}</td>
                  <td><span className="stage">{f.stage}</span></td>
                  <td className="clip" title={f.message}>{f.error_type} {f.message}</td>
                  <td><button className="btn btn-sm" onClick={() => retryFailure(f)}>Retry</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}

export default function FailuresPage() {
  const [params, setParams] = useSearchParams();
  const tab = (params.get("tab") as Tab) || "failures";
  const stats = useAsync(() => api.stats(), [], { pollMs: 5000 });
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Failures</h1>
          <p>Invalid records wait for review. Processing errors retry automatically, then land in the dead letter queue.</p>
        </div>
      </div>
      <Tabs<Tab>
        active={tab}
        onChange={(t) => setParams({ tab: t })}
        tabs={[
          { id: "failures", label: "Processing failures", count: stats.data?.open_failures },
          { id: "rejected", label: "Rejected records", count: stats.data?.pending_rejected },
          { id: "dead", label: "Dead letter", count: stats.data ? stats.data.dead_failures + (stats.data.jobs_by_status.dead ?? 0) : undefined },
        ]}
      />
      {tab === "failures" && <FailuresTable />}
      {tab === "rejected" && <RejectedTable />}
      {tab === "dead" && <DeadLetter />}
    </>
  );
}
