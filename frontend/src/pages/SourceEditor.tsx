import { useEffect, useState, type ReactNode } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { api, ApiError } from "../api";
import { ErrorNote } from "../components/ui";
import { useToast } from "../components/Toast";
import { errorMessage, useAsync } from "../hooks";
import { emptyDraft, fromSource, newRule, toBody, validateDraft, type KV, type SourceDraft } from "../sourceForm";

const TRANSFORMS = ["trim", "collapse_whitespace", "lower", "upper", "title"];

function Check({ label, checked, onChange }: { label: string; checked: boolean; onChange: (v: boolean) => void }) {
  return (
    <label>
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} />
      {label}
    </label>
  );
}

function FieldPicker({ legend, fields, value, onChange }: { legend: string; fields: string[]; value: string[]; onChange: (v: string[]) => void }) {
  return (
    <fieldset style={{ border: 0, padding: 0, margin: "0 0 .9rem" }}>
      <legend style={{ fontWeight: 600, fontSize: ".88rem", marginBottom: ".25rem", padding: 0 }}>{legend}</legend>
      <div className="check-grid">
        {fields.map((f) => (
          <Check key={f} label={f} checked={value.includes(f)} onChange={(on) => onChange(on ? [...value, f] : value.filter((x) => x !== f))} />
        ))}
      </div>
    </fieldset>
  );
}

function KvEditor({ label, hint, rows, onChange }: { label: string; hint?: string; rows: KV[]; onChange: (r: KV[]) => void }) {
  return (
    <div className="field">
      <label>{label}</label>
      {rows.map((r, i) => (
        <div className="row" key={i} style={{ marginBottom: ".3rem" }}>
          <input aria-label={`${label} name ${i + 1}`} placeholder="Name" value={r.key} onChange={(e) => onChange(rows.map((x, j) => (j === i ? { ...x, key: e.target.value } : x)))} />
          <input className="grow" aria-label={`${label} value ${i + 1}`} placeholder="Value" value={r.value} onChange={(e) => onChange(rows.map((x, j) => (j === i ? { ...x, value: e.target.value } : x)))} />
          <button className="btn btn-sm" onClick={() => onChange(rows.filter((_, j) => j !== i))} aria-label={`Remove ${label} ${i + 1}`}>Remove</button>
        </div>
      ))}
      <button className="btn btn-sm" onClick={() => onChange([...rows, { key: "", value: "" }])}>Add</button>
      {hint && <small>{hint}</small>}
    </div>
  );
}

function Section({ title, children, intro }: { title: string; intro?: string; children: ReactNode }) {
  return (
    <section className="card">
      <h2>{title}</h2>
      {intro && <p className="muted">{intro}</p>}
      {children}
    </section>
  );
}

export default function SourceEditor() {
  const { id } = useParams();
  const editing = !!id;
  const nav = useNavigate();
  const toast = useToast();
  const schema = useAsync(() => api.schema(), []);
  const existing = useAsync(() => (id ? api.sources.get(id) : Promise.resolve(null)), [id]);
  const [d, setD] = useState<SourceDraft>(emptyDraft());
  const [errors, setErrors] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);
  const set = <K extends keyof SourceDraft>(k: K, v: SourceDraft[K]) => setD((x) => ({ ...x, [k]: v }));

  useEffect(() => {
    if (existing.data) setD(fromSource(existing.data));
  }, [existing.data]);

  const fields = schema.data?.fields.filter((f) => !f.computed).map((f) => f.name) ?? [];
  const mappable = schema.data?.mappable_fields ?? [];

  const save = async () => {
    const problems = validateDraft(d);
    setErrors(problems);
    if (problems.length) return;
    setSaving(true);
    try {
      const body = toBody(d);
      if (editing && id) await api.sources.update(id, body);
      else await api.sources.create(body);
      toast.success(`Saved ${body.name}.`);
      nav("/sources");
    } catch (e) {
      setErrors(e instanceof ApiError ? e.details : [errorMessage(e)]);
    } finally {
      setSaving(false);
    }
  };

  return (
    <>
      <div className="page-head">
        <div>
          <h1>{editing ? "Edit source" : "New source"}</h1>
          <p>Mapping rules and duplicate handling apply to every file or API run of this source.</p>
        </div>
        <div className="actions">
          <button className="btn" onClick={() => nav("/sources")}>Cancel</button>
          <button className="btn btn-primary" onClick={save} disabled={saving}>{saving ? "Saving…" : "Save source"}</button>
        </div>
      </div>
      <ErrorNote message={existing.error ?? schema.error} />
      {errors.length > 0 && (
        <div className="note note-bad" role="alert">
          <ul className="err-list">{errors.map((e, i) => <li key={i}>{e}</li>)}</ul>
        </div>
      )}

      <Section title="Basics">
        <div className="row">
          <div className="field grow">
            <label htmlFor="name">Name</label>
            <input id="name" style={{ width: "100%" }} value={d.name} onChange={(e) => set("name", e.target.value)} />
          </div>
          <div className="field">
            <label htmlFor="kind">Type</label>
            <select id="kind" value={d.kind} disabled={editing} onChange={(e) => set("kind", e.target.value as SourceDraft["kind"])}>
              <option value="file">File upload (CSV / JSON)</option>
              <option value="api">REST API</option>
            </select>
          </div>
        </div>
        <div className="field">
          <label htmlFor="desc">Description</label>
          <input id="desc" style={{ width: "100%" }} value={d.description} onChange={(e) => set("description", e.target.value)} />
        </div>
      </Section>

      {d.kind === "api" && (
        <>
          <Section title="REST API" intro="Requests are retried with backoff on network errors, 429 and 5xx. A Retry-After header is respected.">
            <div className="row">
              <div className="field grow">
                <label htmlFor="url">URL</label>
                <input id="url" style={{ width: "100%" }} placeholder="https://api.example.com/v1/products" value={d.url} onChange={(e) => set("url", e.target.value)} />
              </div>
              <div className="field">
                <label htmlFor="method">Method</label>
                <select id="method" value={d.method} onChange={(e) => set("method", e.target.value as "GET" | "POST")}>
                  <option>GET</option><option>POST</option>
                </select>
              </div>
            </div>
            <KvEditor label="Headers" rows={d.headers} onChange={(r) => set("headers", r)} hint="Use env:NAME as the value to read a secret from the worker's environment instead of storing it. Stored values are masked after saving." />
            <KvEditor label="Query parameters" rows={d.params} onChange={(r) => set("params", r)} />
            <div className="field">
              <label htmlFor="rp">Records path</label>
              <input id="rp" placeholder="data.items (leave empty if the response is the list)" style={{ width: "100%" }} value={d.recordsPath} onChange={(e) => set("recordsPath", e.target.value)} />
            </div>
          </Section>
          <Section title="Pagination and rate limits">
            <div className="row">
              <div className="field">
                <label htmlFor="pt">Pagination</label>
                <select id="pt" value={d.pagType} onChange={(e) => set("pagType", e.target.value as SourceDraft["pagType"])}>
                  <option value="none">None (single request)</option>
                  <option value="page">Page number</option>
                  <option value="offset">Offset / limit</option>
                  <option value="cursor">Cursor</option>
                  <option value="link_header">Link header (rel=next)</option>
                </select>
              </div>
              {d.pagType !== "none" && (
                <div className="field"><label htmlFor="ps">Page size</label><input id="ps" type="number" value={d.pageSize} onChange={(e) => set("pageSize", e.target.value)} style={{ width: "6rem" }} /></div>
              )}
              {(d.pagType === "page" || d.pagType === "cursor" || d.pagType === "link_header") && (
                <div className="field"><label htmlFor="sp">Page-size parameter</label><input id="sp" value={d.sizeParam} onChange={(e) => set("sizeParam", e.target.value)} /></div>
              )}
              {d.pagType === "page" && (
                <div className="field"><label htmlFor="pp">Page parameter</label><input id="pp" value={d.pageParam} onChange={(e) => set("pageParam", e.target.value)} /></div>
              )}
              {d.pagType === "offset" && (
                <>
                  <div className="field"><label htmlFor="op">Offset parameter</label><input id="op" value={d.offsetParam} onChange={(e) => set("offsetParam", e.target.value)} /></div>
                  <div className="field"><label htmlFor="lp">Limit parameter</label><input id="lp" value={d.limitParam} onChange={(e) => set("limitParam", e.target.value)} /></div>
                </>
              )}
              {d.pagType === "cursor" && (
                <>
                  <div className="field"><label htmlFor="cp">Cursor parameter</label><input id="cp" value={d.cursorParam} onChange={(e) => set("cursorParam", e.target.value)} /></div>
                  <div className="field"><label htmlFor="nc">Next cursor path</label><input id="nc" value={d.nextCursorPath} onChange={(e) => set("nextCursorPath", e.target.value)} /></div>
                </>
              )}
            </div>
            <div className="row">
              <div className="field"><label htmlFor="rps">Max requests per second</label><input id="rps" type="number" min={0} step={0.5} placeholder="No limit" value={d.rps} onChange={(e) => set("rps", e.target.value)} /></div>
              <div className="field"><label htmlFor="mr">Retries per request</label><input id="mr" type="number" min={0} value={d.maxRetries} onChange={(e) => set("maxRetries", e.target.value)} style={{ width: "6rem" }} /></div>
              <div className="field"><label htmlFor="bb">First backoff (s)</label><input id="bb" type="number" min={0} value={d.backoffBase} onChange={(e) => set("backoffBase", e.target.value)} style={{ width: "6rem" }} /></div>
              <div className="field"><label htmlFor="to">Timeout (s)</label><input id="to" type="number" min={1} value={d.timeout} onChange={(e) => set("timeout", e.target.value)} style={{ width: "6rem" }} /></div>
            </div>
          </Section>
          <Section title="Schedule" intro="Runs start automatically while the scheduler service is up. You can always run the source on demand from the Sources list.">
            <div className="row">
              <div className="field"><Check label="Run on a schedule" checked={d.scheduleEnabled} onChange={(v) => set("scheduleEnabled", v)} /></div>
              {d.scheduleEnabled && (
                <>
                  <div className="field">
                    <label htmlFor="sm">Repeat</label>
                    <select id="sm" value={d.scheduleMode} onChange={(e) => set("scheduleMode", e.target.value as "interval" | "cron")}>
                      <option value="interval">Every N seconds</option>
                      <option value="cron">Cron expression (UTC)</option>
                    </select>
                  </div>
                  {d.scheduleMode === "interval" ? (
                    <div className="field"><label htmlFor="si">Seconds</label><input id="si" type="number" min={10} value={d.intervalSeconds} onChange={(e) => set("intervalSeconds", e.target.value)} /></div>
                  ) : (
                    <div className="field"><label htmlFor="sc">Cron</label><input id="sc" value={d.cron} onChange={(e) => set("cron", e.target.value)} className="mono" /></div>
                  )}
                </>
              )}
            </div>
          </Section>
        </>
      )}

      <Section title="Field mapping" intro="Map each field in the source to a product field. Values are trimmed, typed and converted (dates to ISO 8601, prices to USD, weights to kg) after mapping.">
        <div className="field"><Check label="Also pass through source fields that already have a product field name" checked={d.autoMap} onChange={(v) => set("autoMap", v)} /></div>
        <div className="table-wrap">
          <table className="rules">
            <thead><tr><th>Product field</th><th>Source field (dot path)</th><th>Default / constant</th><th>Clean-up</th><th /></tr></thead>
            <tbody>
              {d.rules.map((r, i) => (
                <tr key={r.id}>
                  <td>
                    <select aria-label={`Product field ${i + 1}`} value={r.target} onChange={(e) => set("rules", d.rules.map((x) => (x.id === r.id ? { ...x, target: e.target.value } : x)))}>
                      <option value="">Choose…</option>
                      {mappable.map((m) => <option key={m} value={m}>{m}</option>)}
                    </select>
                  </td>
                  <td><input aria-label={`Source field ${i + 1}`} placeholder="e.g. pricing.amount" value={r.source} onChange={(e) => set("rules", d.rules.map((x) => (x.id === r.id ? { ...x, source: e.target.value } : x)))} /></td>
                  <td><input aria-label={`Default ${i + 1}`} value={r.default} onChange={(e) => set("rules", d.rules.map((x) => (x.id === r.id ? { ...x, default: e.target.value } : x)))} /></td>
                  <td>
                    <select aria-label={`Clean-up ${i + 1}`} value={r.transforms[0] ?? ""} onChange={(e) => set("rules", d.rules.map((x) => (x.id === r.id ? { ...x, transforms: e.target.value ? [e.target.value] : [] } : x)))}>
                      <option value="">None</option>
                      {TRANSFORMS.map((t) => <option key={t} value={t}>{t.replace("_", " ")}</option>)}
                    </select>
                  </td>
                  <td><button className="btn btn-sm" onClick={() => set("rules", d.rules.filter((x) => x.id !== r.id))} aria-label={`Remove mapping ${i + 1}`}>Remove</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="actions" style={{ marginTop: ".6rem" }}>
          <button className="btn btn-sm" onClick={() => set("rules", [...d.rules, newRule()])}>Add mapping</button>
        </div>
      </Section>

      <Section title="Duplicates" intro="A record is a duplicate when its matching key equals an existing record's, or, with fuzzy matching on, when its names are nearly identical within the same block (for example the same brand). Names that differ only by a model number are never treated as duplicates.">
        <div className="row">
          <div className="field">
            <label htmlFor="pol">When a duplicate is found</label>
            <select id="pol" value={d.policy} onChange={(e) => set("policy", e.target.value as SourceDraft["policy"])}>
              <option value="skip">Skip: keep the existing record</option>
              <option value="merge">Merge: fill gaps and update changed fields</option>
              <option value="overwrite">Overwrite: replace the existing record</option>
            </select>
          </div>
          {d.policy === "merge" && (
            <div className="field">
              <label htmlFor="mp">On conflicting values keep</label>
              <select id="mp" value={d.mergePrefer} onChange={(e) => set("mergePrefer", e.target.value as "incoming" | "existing")}>
                <option value="incoming">The new value</option>
                <option value="existing">The existing value</option>
              </select>
            </div>
          )}
        </div>
        <FieldPicker legend="Exact matching key (all selected fields must be equal)" fields={fields} value={d.exactKeys} onChange={(v) => set("exactKeys", v)} />
        <div className="field"><Check label="Also detect near-identical records (fuzzy matching)" checked={d.fuzzyOn} onChange={(v) => set("fuzzyOn", v)} /></div>
        {d.fuzzyOn && (
          <>
            <FieldPicker legend="Fields to compare" fields={fields} value={d.fuzzyFields} onChange={(v) => set("fuzzyFields", v)} />
            <FieldPicker legend="Only compare records that share (blocking)" fields={fields} value={d.blockOn} onChange={(v) => set("blockOn", v)} />
            <div className="field">
              <label htmlFor="th">Similarity threshold (0–100)</label>
              <input id="th" type="number" min={0} max={100} value={d.fuzzyThreshold} onChange={(e) => set("fuzzyThreshold", e.target.value)} style={{ width: "6rem" }} />
              <small>Higher is stricter. 90 catches casing, spacing and small typos.</small>
            </div>
          </>
        )}
      </Section>
    </>
  );
}
