import { useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, uploadFile } from "../api";
import { Empty, ErrorNote } from "../components/ui";
import { useToast } from "../components/Toast";
import { fmtBytes } from "../format";
import { errorMessage, useAsync } from "../hooks";

const ACCEPT = ".csv,.json,.jsonl,.ndjson,.xlsx";

export default function UploadPage() {
  const sources = useAsync(() => api.sources.list(), []);
  const nav = useNavigate();
  const toast = useToast();
  const input = useRef<HTMLInputElement>(null);
  const [sourceId, setSourceId] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [chunk, setChunk] = useState("");
  const [over, setOver] = useState(false);
  const [pct, setPct] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  const fileSources = (sources.data ?? []).filter((s) => s.kind === "file");
  const selected = sourceId || fileSources[0]?.id || "";

  const pick = (f: File | undefined) => {
    setError(null);
    if (!f) return;
    if (!/\.(csv|json|jsonl|ndjson|xlsx)$/i.test(f.name)) {
      setFile(null);
      setError("Only .csv, .xlsx, .json and .jsonl files can be imported.");
      return;
    }
    setFile(f);
  };

  const submit = async () => {
    if (!file || !selected) return;
    setError(null);
    setPct(0);
    try {
      const job = await uploadFile(selected, file, chunk ? Number(chunk) : null, setPct);
      toast.success(`Uploaded ${file.name}. Processing started.`);
      nav(`/jobs/${job.id}`);
    } catch (e) {
      setError(errorMessage(e));
      setPct(null);
    }
  };

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Upload a file</h1>
          <p>CSV, Excel (.xlsx), JSON (an array of objects) or JSON Lines. Large files are processed in the background.</p>
        </div>
      </div>
      <ErrorNote message={sources.error} onRetry={sources.reload} />
      {sources.data && fileSources.length === 0 ? (
        <Empty title="No file source yet">
          A source says how columns map to product fields and what to do with duplicates.{" "}
          <Link to="/sources/new">Create a file source</Link> first.
        </Empty>
      ) : (
        <div className="card">
          <div className="row">
            <div className="field grow">
              <label htmlFor="source">Source</label>
              <select id="source" value={selected} onChange={(e) => setSourceId(e.target.value)} style={{ width: "100%" }}>
                {fileSources.map((s) => (
                  <option key={s.id} value={s.id}>{s.name} (duplicates: {s.duplicate_policy})</option>
                ))}
              </select>
              <small>Mapping rules and the duplicate policy of this source are applied to the file.</small>
            </div>
            <div className="field">
              <label htmlFor="chunk">Chunk size</label>
              <input id="chunk" type="number" min={10} max={10000} placeholder="500" value={chunk} onChange={(e) => setChunk(e.target.value)} style={{ width: "7rem" }} />
            </div>
          </div>

          <div
            className={`drop ${over ? "drop-over" : ""}`}
            role="button"
            tabIndex={0}
            onClick={() => input.current?.click()}
            onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && input.current?.click()}
            onDragOver={(e) => { e.preventDefault(); setOver(true); }}
            onDragLeave={() => setOver(false)}
            onDrop={(e) => { e.preventDefault(); setOver(false); pick(e.dataTransfer.files[0]); }}
          >
            {file ? (
              <><strong>{file.name}</strong><br /><span className="muted">{fmtBytes(file.size)} · click to choose a different file</span></>
            ) : (
              <><strong>Drop a file here</strong><br /><span className="muted">or click to browse</span></>
            )}
            <input ref={input} type="file" accept={ACCEPT} hidden data-testid="file-input" onChange={(e) => pick(e.target.files?.[0])} />
          </div>

          {pct !== null && (
            <div className="bar" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100} aria-label="Upload progress">
              <i style={{ width: `${pct}%` }} />
            </div>
          )}
          <ErrorNote message={error} />
          <div className="actions" style={{ marginTop: "1rem" }}>
            <button className="btn btn-primary" disabled={!file || !selected || pct !== null} onClick={submit}>
              {pct !== null ? `Uploading… ${pct}%` : "Upload and process"}
            </button>
          </div>
        </div>
      )}
    </>
  );
}
