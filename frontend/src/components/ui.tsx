import { useEffect, type ReactNode } from "react";
import { fmtNum, humanize } from "../format";
import type { Job, JobStatus } from "../types";

// ---------------------------------------------------------------- status
const TONE: Record<string, string> = {
  queued: "neutral",
  running: "active",
  completed: "ok",
  retry_scheduled: "warn",
  dead: "bad",
  cancelled: "neutral",
  open: "warn",
  resolved: "ok",
  pending: "warn",
  reprocessed: "ok",
  discarded: "neutral",
};

export function StatusPill({ status }: { status: JobStatus | string }) {
  return (
    <span className={`pill pill-${TONE[status] ?? "neutral"}`} data-testid="status-pill">
      {humanize(status)}
    </span>
  );
}

// ---------------------------------------------------------------- outcome ribbon
type RibbonJob = Pick<
  Job,
  | "created_count"
  | "updated_count"
  | "skipped_count"
  | "rejected_count"
  | "failed_count"
  | "processed_count"
  | "total_records"
  | "status"
>;

export const RIBBON_SEGMENTS = [
  { key: "created_count", label: "created", cls: "seg-created" },
  { key: "updated_count", label: "updated", cls: "seg-updated" },
  { key: "skipped_count", label: "skipped as duplicates", cls: "seg-skipped" },
  { key: "rejected_count", label: "rejected", cls: "seg-rejected" },
  { key: "failed_count", label: "failed", cls: "seg-failed" },
] as const;

/** One bar per job: how every processed record ended up. The unprocessed remainder is hatched. */
export function OutcomeRibbon({ job, tall = false }: { job: RibbonJob; tall?: boolean }) {
  const total = Math.max(job.total_records ?? 0, job.processed_count, 1);
  const label =
    RIBBON_SEGMENTS.map((s) => `${fmtNum(job[s.key])} ${s.label}`).join(", ") +
    (job.total_records ? `, of ${fmtNum(job.total_records)} records` : "");
  const remainder = job.total_records ? Math.max(0, job.total_records - job.processed_count) : 0;
  return (
    <div className={`ribbon ${tall ? "ribbon-tall" : ""}`} role="img" aria-label={label} data-testid="ribbon">
      {RIBBON_SEGMENTS.map((s) =>
        job[s.key] > 0 ? (
          <span
            key={s.key}
            className={`seg ${s.cls}`}
            style={{ width: `${(job[s.key] / total) * 100}%` }}
            title={`${fmtNum(job[s.key])} ${s.label}`}
            data-seg={s.key}
          />
        ) : null,
      )}
      {remainder > 0 && (
        <span
          className={`seg seg-todo ${job.status === "running" ? "seg-live" : ""}`}
          style={{ width: `${(remainder / total) * 100}%` }}
        />
      )}
    </div>
  );
}

export function RibbonLegend({ job }: { job: RibbonJob }) {
  return (
    <dl className="legend">
      {RIBBON_SEGMENTS.map((s) => (
        <div key={s.key}>
          <dt>
            <i className={`swatch ${s.cls}`} />
            {s.label}
          </dt>
          <dd>{fmtNum(job[s.key])}</dd>
        </div>
      ))}
    </dl>
  );
}

// ---------------------------------------------------------------- misc
export function Pager({
  page,
  size,
  total,
  onPage,
}: {
  page: number;
  size: number;
  total: number;
  onPage: (p: number) => void;
}) {
  const pages = Math.max(1, Math.ceil(total / size));
  if (total <= size) return <div className="pager muted">{fmtNum(total)} total</div>;
  return (
    <nav className="pager" aria-label="Pagination">
      <button className="btn btn-quiet" disabled={page <= 1} onClick={() => onPage(page - 1)}>
        Previous
      </button>
      <span>
        Page {page} of {fmtNum(pages)} <span className="muted">({fmtNum(total)} total)</span>
      </span>
      <button className="btn btn-quiet" disabled={page >= pages} onClick={() => onPage(page + 1)}>
        Next
      </button>
    </nav>
  );
}

export function Modal({ title, onClose, children, wide = false }: { title: string; onClose: () => void; children: ReactNode; wide?: boolean }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className={`modal ${wide ? "modal-wide" : ""}`} role="dialog" aria-modal="true" aria-label={title}>
        <header>
          <h2>{title}</h2>
          <button className="btn btn-quiet" onClick={onClose} aria-label="Close">
            Close
          </button>
        </header>
        <div className="modal-body">{children}</div>
      </div>
    </div>
  );
}

export function ErrorNote({ message, onRetry }: { message: string | null; onRetry?: () => void }) {
  if (!message) return null;
  return (
    <div className="note note-bad" role="alert">
      <span>{message}</span>
      {onRetry && (
        <button className="btn btn-quiet" onClick={onRetry}>
          Try again
        </button>
      )}
    </div>
  );
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="empty">
      <strong>{title}</strong>
      {children && <p>{children}</p>}
    </div>
  );
}

export function JsonBlock({ value }: { value: unknown }) {
  return <pre className="json">{JSON.stringify(value, null, 2)}</pre>;
}

export function Tabs<T extends string>({
  tabs,
  active,
  onChange,
}: {
  tabs: { id: T; label: string; count?: number }[];
  active: T;
  onChange: (t: T) => void;
}) {
  return (
    <div className="tabs" role="tablist">
      {tabs.map((t) => (
        <button
          key={t.id}
          role="tab"
          aria-selected={t.id === active}
          className={t.id === active ? "tab tab-on" : "tab"}
          onClick={() => onChange(t.id)}
        >
          {t.label}
          {t.count !== undefined && <span className="tab-count">{fmtNum(t.count)}</span>}
        </button>
      ))}
    </div>
  );
}
