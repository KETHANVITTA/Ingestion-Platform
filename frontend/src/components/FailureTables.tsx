import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { fmtRelative, fmtTime } from "../format";
import { errorMessage, useAsync } from "../hooks";
import type { Failure, Rejected } from "../types";
import { useToast } from "./Toast";
import { Empty, ErrorNote, JsonBlock, Modal, Pager, StatusPill } from "./ui";

function useSelection() {
  const [sel, setSel] = useState<Set<string>>(new Set());
  const toggle = (id: string) =>
    setSel((s) => {
      const n = new Set(s);
      if (n.has(id)) n.delete(id);
      else n.add(id);
      return n;
    });
  return { sel, toggle, clear: () => setSel(new Set()), setAll: (ids: string[]) => setSel(new Set(ids)) };
}

// =============================================================== failures
export function FailuresTable({ jobId, statuses = "open,dead", showJob = true }: { jobId?: string; statuses?: string; showJob?: boolean }) {
  const toast = useToast();
  const [page, setPage] = useState(1);
  const [status, setStatus] = useState(statuses);
  const [stage, setStage] = useState("");
  const list = useAsync(() => api.failures.list({ job_id: jobId, status, stage, page, size: 25 }), [jobId, status, stage, page], {
    pollMs: 4000,
  });
  const { sel, toggle, clear } = useSelection();
  const [detail, setDetail] = useState<Failure | null>(null);

  const retry = async (ids: string[]) => {
    try {
      const r = await api.failures.retry({ ids });
      toast.success(r.message);
      clear();
      setTimeout(list.reload, 800);
    } catch (e) {
      toast.error(errorMessage(e));
    }
  };
  const items = list.data?.items ?? [];

  return (
    <>
      <div className="row" style={{ marginBottom: ".75rem" }}>
        <div>
          <label htmlFor="f-status">Status</label>
          <select id="f-status" value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }}>
            <option value="open,dead">Needs attention</option>
            <option value="open">Open (will retry)</option>
            <option value="dead">Dead (retries exhausted)</option>
            <option value="resolved">Resolved</option>
            <option value="open,dead,resolved">All</option>
          </select>
        </div>
        <div>
          <label htmlFor="f-stage">Stage</label>
          <select id="f-stage" value={stage} onChange={(e) => { setStage(e.target.value); setPage(1); }}>
            <option value="">Any</option>
            {["fetch", "read", "transform", "dedupe", "persist", "index", "job"].map((s) => <option key={s}>{s}</option>)}
          </select>
        </div>
        <div className="actions" style={{ marginLeft: "auto" }}>
          <button className="btn" disabled={sel.size === 0} onClick={() => retry([...sel])}>Retry selected ({sel.size})</button>
        </div>
      </div>
      <ErrorNote message={list.error} onRetry={list.reload} />
      {list.data && items.length === 0 && <Empty title="No failures here">Records that hit a processing error show up with the stage that failed, and are retried automatically with backoff.</Empty>}
      {items.length > 0 && (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th aria-label="Select" />
                <th>When</th>{showJob && <th>Job</th>}<th>Record</th><th>Stage</th><th>Error</th><th>Status</th><th>Attempts</th><th>Next retry</th><th />
              </tr>
            </thead>
            <tbody>
              {items.map((f) => (
                <tr key={f.id} data-testid="failure-row">
                  <td>{f.status !== "resolved" && <input type="checkbox" aria-label={`Select failure ${f.record_ref}`} checked={sel.has(f.id)} onChange={() => toggle(f.id)} />}</td>
                  <td>{fmtTime(f.created_at)}</td>
                  {showJob && <td><Link to={`/jobs/${f.job_id}`} className="mono">{f.job_id.slice(0, 8)}</Link></td>}
                  <td className="mono">{f.record_ref}</td>
                  <td><span className="stage">{f.stage}</span></td>
                  <td className="clip" title={f.message}><strong>{f.error_type}</strong> {f.message}</td>
                  <td><StatusPill status={f.status} /></td>
                  <td className="num">{f.attempts}/{f.max_attempts}</td>
                  <td>{f.status === "open" ? fmtRelative(f.next_retry_at) : "–"}</td>
                  <td>
                    <div className="actions">
                      <button className="btn btn-sm" onClick={() => setDetail(f)}>Details</button>
                      {f.status !== "resolved" && <button className="btn btn-sm" onClick={() => retry([f.id])}>Retry</button>}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {list.data && <Pager page={page} size={25} total={list.data.total} onPage={setPage} />}
      {detail && (
        <Modal title={`${detail.stage} failure`} onClose={() => setDetail(null)} wide>
          <dl className="kv">
            <dt>Error</dt><dd className="wrap-anywhere">{detail.error_type}: {detail.message}</dd>
            <dt>Record</dt><dd className="mono">{detail.record_ref}</dd>
            <dt>Job</dt><dd><Link to={`/jobs/${detail.job_id}`}>{detail.job_id}</Link></dd>
            <dt>Recorded</dt><dd>{fmtTime(detail.created_at)}</dd>
            <dt>Attempts</dt><dd>{detail.attempts} of {detail.max_attempts}</dd>
          </dl>
          {detail.payload != null && (<><h3>Stored payload</h3><JsonBlock value={detail.payload} /></>)}
        </Modal>
      )}
    </>
  );
}

// =============================================================== rejected
function EditRejected({ rec, onClose, onSaved }: { rec: Rejected; onClose: () => void; onSaved: () => void }) {
  const toast = useToast();
  const [text, setText] = useState(JSON.stringify(rec.raw, null, 2));
  const [err, setErr] = useState<string | null>(null);
  const save = async (reprocess: boolean) => {
    let raw: Record<string, unknown>;
    try {
      raw = JSON.parse(text);
      if (raw === null || typeof raw !== "object" || Array.isArray(raw)) throw new Error("The record must be a JSON object.");
    } catch (e) {
      setErr(`This is not valid JSON: ${errorMessage(e)}`);
      return;
    }
    try {
      await api.rejected.edit(rec.id, raw);
      if (reprocess) {
        const r = await api.rejected.reprocess({ ids: [rec.id] });
        toast.success(r.message);
      } else toast.success("Saved. Reprocess it when you are ready.");
      onSaved();
      onClose();
    } catch (e) {
      setErr(errorMessage(e));
    }
  };
  return (
    <Modal title={`Fix row ${rec.row_number}`} onClose={onClose} wide>
      <ul className="err-list" style={{ marginBottom: ".75rem" }}>
        {rec.errors.map((e, i) => <li key={i}><strong>{e.field}</strong>: {e.message}</li>)}
      </ul>
      <label htmlFor="raw-json">Source record (as it arrived)</label>
      <textarea id="raw-json" rows={14} value={text} onChange={(e) => setText(e.target.value)} spellCheck={false} />
      <ErrorNote message={err} />
      <div className="actions" style={{ marginTop: ".75rem" }}>
        <button className="btn btn-primary" onClick={() => save(true)}>Save and reprocess</button>
        <button className="btn" onClick={() => save(false)}>Save only</button>
      </div>
    </Modal>
  );
}

export function RejectedTable({ jobId }: { jobId?: string }) {
  const toast = useToast();
  const [page, setPage] = useState(1);
  const [status, setStatus] = useState("pending");
  const list = useAsync(() => api.rejected.list({ job_id: jobId, status, page, size: 25 }), [jobId, status, page], { pollMs: 5000 });
  const { sel, toggle, clear, setAll } = useSelection();
  const [editing, setEditing] = useState<Rejected | null>(null);
  const items = list.data?.items ?? [];

  const act = async (fn: () => Promise<{ message: string }>) => {
    try {
      toast.success((await fn()).message);
      clear();
      setTimeout(list.reload, 800);
    } catch (e) {
      toast.error(errorMessage(e));
    }
  };

  return (
    <>
      <div className="row" style={{ marginBottom: ".75rem" }}>
        <div>
          <label htmlFor="r-status">Status</label>
          <select id="r-status" value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); clear(); }}>
            <option value="pending">Waiting for review</option>
            <option value="reprocessed">Reprocessed</option>
            <option value="discarded">Discarded</option>
          </select>
        </div>
        {status === "pending" && (
          <div className="actions" style={{ marginLeft: "auto" }}>
            <button className="btn" disabled={!sel.size} onClick={() => act(() => api.rejected.reprocess({ ids: [...sel] }))}>Reprocess selected ({sel.size})</button>
            {jobId && <button className="btn" disabled={!items.length} onClick={() => act(() => api.rejected.reprocess({ job_id: jobId }))}>Reprocess all for this job</button>}
            <button className="btn btn-danger" disabled={!sel.size} onClick={() => act(() => api.rejected.discard([...sel]))}>Discard selected</button>
          </div>
        )}
      </div>
      <ErrorNote message={list.error} onRetry={list.reload} />
      {list.data && items.length === 0 && <Empty title="Nothing rejected">Records that fail validation are kept here with the exact errors, so you can fix and reprocess them.</Empty>}
      {items.length > 0 && (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th><input type="checkbox" aria-label="Select all" checked={sel.size === items.length} onChange={(e) => (e.target.checked ? setAll(items.map((i) => i.id)) : clear())} /></th>
                <th>Row</th><th>Job</th><th>Errors</th><th>Source data</th><th />
              </tr>
            </thead>
            <tbody>
              {items.map((r) => (
                <tr key={r.id} data-testid="rejected-row">
                  <td>{r.status === "pending" && <input type="checkbox" aria-label={`Select row ${r.row_number}`} checked={sel.has(r.id)} onChange={() => toggle(r.id)} />}</td>
                  <td className="num">{r.row_number}</td>
                  <td><Link to={`/jobs/${r.job_id}`} className="mono">{r.job_id.slice(0, 8)}</Link></td>
                  <td>
                    <ul className="err-list">
                      {r.errors.map((e, i) => <li key={i}><span className="stage">{e.field}</span> {e.message}</li>)}
                    </ul>
                  </td>
                  <td className="clip mono" title={JSON.stringify(r.raw)}>{JSON.stringify(r.raw)}</td>
                  <td>{r.status === "pending" && <button className="btn btn-sm" onClick={() => setEditing(r)}>Fix…</button>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {list.data && <Pager page={page} size={25} total={list.data.total} onPage={setPage} />}
      {editing && <EditRejected rec={editing} onClose={() => setEditing(null)} onSaved={list.reload} />}
    </>
  );
}
