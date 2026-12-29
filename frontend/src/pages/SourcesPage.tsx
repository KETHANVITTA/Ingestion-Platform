import { Link, useNavigate } from "react-router-dom";
import { api } from "../api";
import { Empty, ErrorNote } from "../components/ui";
import { useToast } from "../components/Toast";
import { fmtRelative, fmtTime } from "../format";
import { errorMessage, useAsync } from "../hooks";
import type { Source } from "../types";

function schedule(s: Source): string {
  if (s.kind === "file") return "Manual uploads";
  if (!s.schedule_enabled) return "On demand only";
  const when = s.schedule_cron ? `cron ${s.schedule_cron}` : `every ${s.schedule_interval_seconds}s`;
  return `${when} · next ${fmtRelative(s.next_run_at)}`;
}

export default function SourcesPage() {
  const sources = useAsync(() => api.sources.list(), [], { pollMs: 10000 });
  const toast = useToast();
  const nav = useNavigate();

  const run = async (s: Source) => {
    try {
      const job = await api.sources.run(s.id);
      toast.success(`Started ${s.name}.`);
      nav(`/jobs/${job.id}`);
    } catch (e) {
      toast.error(errorMessage(e));
    }
  };
  const remove = async (s: Source) => {
    if (!window.confirm(`Delete "${s.name}"? Its jobs and failures are removed; ingested records are kept.`)) return;
    try {
      await api.sources.remove(s.id);
      toast.success(`Deleted ${s.name}.`);
      sources.reload();
    } catch (e) {
      toast.error(errorMessage(e));
    }
  };

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Sources</h1>
          <p>Where data comes from: how its fields map onto products, and what happens to duplicates.</p>
        </div>
        <Link to="/sources/new" className="btn btn-primary" style={{ textDecoration: "none" }}>New source</Link>
      </div>
      <ErrorNote message={sources.error} onRetry={sources.reload} />
      {sources.data?.length === 0 && (
        <Empty title="No sources yet">Create one for a CSV/JSON supplier or a REST API. The <code>sample-data</code> folder has ready-made configurations.</Empty>
      )}
      {!!sources.data?.length && (
        <div className="table-wrap">
          <table>
            <thead>
              <tr><th>Name</th><th>Type</th><th>Duplicates</th><th>Schedule</th><th>Last run</th><th /></tr>
            </thead>
            <tbody>
              {sources.data.map((s) => (
                <tr key={s.id} data-testid="source-row">
                  <td><Link to={`/sources/${s.id}`}><strong>{s.name}</strong></Link>{s.description && <div className="muted">{s.description}</div>}</td>
                  <td>{s.kind === "api" ? "REST API" : "File upload"}</td>
                  <td>{s.duplicate_policy}{s.dedupe.fuzzy ? " + fuzzy" : ""}</td>
                  <td>{schedule(s)}</td>
                  <td>{fmtTime(s.last_run_at)}</td>
                  <td>
                    <div className="actions">
                      {s.kind === "api" && <button className="btn btn-sm" onClick={() => run(s)}>Run now</button>}
                      <Link to={`/sources/${s.id}`} className="btn btn-sm" style={{ textDecoration: "none" }}>Edit</Link>
                      <button className="btn btn-sm btn-danger" onClick={() => remove(s)}>Delete</button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
