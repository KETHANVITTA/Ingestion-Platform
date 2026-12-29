import { Link, NavLink, Route, Routes } from "react-router-dom";
import { api } from "./api";
import { useAsync } from "./hooks";
import { fmtNum } from "./format";
import FailuresPage from "./pages/FailuresPage";
import JobDetailPage from "./pages/JobDetailPage";
import JobsPage from "./pages/JobsPage";
import SearchPage from "./pages/SearchPage";
import SourceEditor from "./pages/SourceEditor";
import SourcesPage from "./pages/SourcesPage";
import UploadPage from "./pages/UploadPage";

function Rail() {
  const stats = useAsync(() => api.stats(), [], { pollMs: 5000 });
  const health = useAsync(() => api.ready(), [], { pollMs: 15000 });
  const s = stats.data;
  const healthy = health.data && Object.values(health.data).every((v) => v === "ok");
  const active = s ? (s.jobs_by_status.running ?? 0) + (s.jobs_by_status.queued ?? 0) + (s.jobs_by_status.retry_scheduled ?? 0) : 0;
  return (
    <aside className="rail">
      <Link to="/" className="brand">
        <svg width="28" height="28" viewBox="0 0 32 32" aria-hidden="true">
          <rect width="32" height="32" rx="6" fill="#0c2a42" />
          <path d="M7 21h18M7 15h12M7 9h6" stroke="#f26b1d" strokeWidth="3" strokeLinecap="round" />
        </svg>
        Intake
      </Link>
      <nav aria-label="Main">
        <NavLink to="/" end>Search</NavLink>
        <NavLink to="/upload">Upload</NavLink>
        <NavLink to="/sources">Sources</NavLink>
        <NavLink to="/jobs">Jobs</NavLink>
        <NavLink to="/failures">Failures</NavLink>
      </nav>
      <div className="rail-foot">
        {s && (
          <dl>
            <dt>Records</dt>
            <dd>{fmtNum(s.records)}</dd>
            <dt>Active jobs</dt>
            <dd>{fmtNum(active)}</dd>
            <dt>Open failures</dt>
            <dd className={s.open_failures ? "hot" : ""}>
              <Link to="/failures?tab=failures">{fmtNum(s.open_failures)}</Link>
            </dd>
            <dt>Rejected</dt>
            <dd className={s.pending_rejected ? "hot" : ""}>
              <Link to="/failures?tab=rejected">{fmtNum(s.pending_rejected)}</Link>
            </dd>
            <dt>Dead letter</dt>
            <dd className={s.dead_failures + (s.jobs_by_status.dead ?? 0) ? "hot" : ""}>
              <Link to="/failures?tab=dead">{fmtNum(s.dead_failures + (s.jobs_by_status.dead ?? 0))}</Link>
            </dd>
          </dl>
        )}
        <div className="health" title={health.data ? JSON.stringify(health.data) : "checking"}>
          <span className={`dot ${health.data ? (healthy ? "dot-ok" : "dot-bad") : ""}`} />
          {health.error ? "Backend unreachable" : health.data ? (healthy ? "All services up" : "Service degraded") : "Checking…"}
        </div>
      </div>
    </aside>
  );
}

export default function App() {
  return (
    <div className="shell">
      <Rail />
      <main>
        <Routes>
          <Route path="/" element={<SearchPage />} />
          <Route path="/upload" element={<UploadPage />} />
          <Route path="/sources" element={<SourcesPage />} />
          <Route path="/sources/new" element={<SourceEditor />} />
          <Route path="/sources/:id" element={<SourceEditor />} />
          <Route path="/jobs" element={<JobsPage />} />
          <Route path="/jobs/:id" element={<JobDetailPage />} />
          <Route path="/failures" element={<FailuresPage />} />
          <Route path="*" element={<p>Page not found. <Link to="/">Back to search</Link></p>} />
        </Routes>
      </main>
    </div>
  );
}
