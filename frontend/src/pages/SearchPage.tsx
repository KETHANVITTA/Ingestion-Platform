import { useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { Empty, ErrorNote, JsonBlock, Modal, Pager } from "../components/ui";
import { fmtNum, fmtTime, parseHighlight } from "../format";
import { useAsync, useDebounced } from "../hooks";
import { PAGE_SIZE, SORTS, activeFilterCount, buildSearchRequest, emptySearch, type SearchState, type SortKey } from "../searchRequest";
import type { SearchHit } from "../types";

const usd = (v: unknown) =>
  typeof v === "number" ? v.toLocaleString("en-US", { style: "currency", currency: "USD" }) : "–";

function Highlighted({ text, snippets }: { text: string; snippets?: string[] }) {
  const parts = snippets?.length ? parseHighlight(snippets[0]) : [{ text, hit: false }];
  return (
    <>
      {parts.map((p, i) => (p.hit ? <mark key={i}>{p.text}</mark> : <span key={i}>{p.text}</span>))}
    </>
  );
}

function FacetGroup({
  legend,
  options,
  selected,
  onToggle,
}: {
  legend: string;
  options: { value: string | number; count: number }[];
  selected: string[];
  onToggle: (v: string) => void;
}) {
  const shown = new Map(options.map((o) => [String(o.value), o.count]));
  for (const s of selected) if (!shown.has(s)) shown.set(s, 0);
  if (shown.size === 0) return null;
  return (
    <fieldset>
      <legend>{legend}</legend>
      {[...shown.entries()].map(([value, count]) => (
        <label key={value} className="facet-opt">
          <input type="checkbox" checked={selected.includes(value)} onChange={() => onToggle(value)} />
          <span>{value}</span>
          <span>{fmtNum(count)}</span>
        </label>
      ))}
    </fieldset>
  );
}

function RecordDrawer({ id, onClose }: { id: string; onClose: () => void }) {
  const rec = useAsync(() => api.record(id), [id]);
  return (
    <Modal title="Record" onClose={onClose} wide>
      <ErrorNote message={rec.error} />
      {rec.data && (
        <>
          <dl className="kv">
            <dt>Record ID</dt>
            <dd className="mono">{rec.data.id}</dd>
            <dt>Version</dt>
            <dd>{rec.data.version}</dd>
            <dt>Search index</dt>
            <dd>{rec.data.index_state}</dd>
            <dt>Last updated</dt>
            <dd>{fmtTime(rec.data.updated_at)}</dd>
          </dl>
          <h3>Normalised fields</h3>
          <JsonBlock value={rec.data.canonical} />
          <h3>History</h3>
          <div className="table-wrap">
            <table>
              <thead>
                <tr><th>When</th><th>What happened</th><th>Details</th></tr>
              </thead>
              <tbody>
                {rec.data.audit.map((a, i) => (
                  <tr key={i}>
                    <td>{fmtTime(a.at)}</td>
                    <td>{a.action.replace(/_/g, " ")}</td>
                    <td className="mono wrap-anywhere">{JSON.stringify(a.details)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </Modal>
  );
}

export default function SearchPage() {
  const [state, setState] = useState<SearchState>(emptySearch);
  const [open, setOpen] = useState<string | null>(null);
  const debouncedQ = useDebounced(state.q, 300);
  const debouncedRanges = useDebounced(
    [state.priceMin, state.priceMax, state.ratingMin, state.releaseFrom, state.releaseTo].join("|"),
    400,
  );
  const req = useMemo(
    () => buildSearchRequest(state),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [debouncedQ, debouncedRanges, state.categories, state.brands, state.tags, state.currencies, state.inStock, state.sort, state.page],
  );
  const result = useAsync(() => api.search(req), [JSON.stringify(req)]);
  const data = result.data;

  // a new query/filter always starts on page 1
  const patch = (p: Partial<SearchState>) => setState((s) => ({ ...s, page: 1, ...p }));
  const toggle = (key: "categories" | "brands" | "tags" | "currencies") => (v: string) =>
    patch({ [key]: state[key].includes(v) ? state[key].filter((x) => x !== v) : [...state[key], v] });

  useEffect(() => {
    document.title = "Search · Intake";
  }, []);
  const filters = activeFilterCount(state);

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Search products</h1>
          <p>Everything ingested from files and APIs, normalised to USD and kilograms.</p>
        </div>
      </div>
      <form className="search-bar" role="search" onSubmit={(e) => e.preventDefault()}>
        <input
          type="search"
          aria-label="Search products"
          placeholder="Try “wireless mouse”, a SKU, or a brand"
          value={state.q}
          onChange={(e) => patch({ q: e.target.value })}
          data-testid="search-input"
        />
        <select aria-label="Sort results" value={state.sort} onChange={(e) => patch({ sort: e.target.value as SortKey })}>
          {SORTS.map((s) => (
            <option key={s.id} value={s.id}>{s.label}</option>
          ))}
        </select>
      </form>
      <ErrorNote message={result.error} onRetry={result.reload} />
      <div className="search-layout">
        <aside className="facets" aria-label="Filters">
          <FacetGroup legend="Category" options={data?.facets.category ?? []} selected={state.categories} onToggle={toggle("categories")} />
          <FacetGroup legend="Brand" options={data?.facets.brand ?? []} selected={state.brands} onToggle={toggle("brands")} />
          <FacetGroup legend="Tags" options={data?.facets.tags ?? []} selected={state.tags} onToggle={toggle("tags")} />
          <FacetGroup legend="Original currency" options={data?.facets.currency ?? []} selected={state.currencies} onToggle={toggle("currencies")} />
          <fieldset>
            <legend>Availability</legend>
            <select aria-label="Availability" value={state.inStock} onChange={(e) => patch({ inStock: e.target.value as SearchState["inStock"] })}>
              <option value="any">Any</option>
              <option value="true">In stock</option>
              <option value="false">Out of stock</option>
            </select>
          </fieldset>
          <fieldset>
            <legend>Price (USD)</legend>
            <div className="range-pair">
              <input type="number" min={0} placeholder="Min" aria-label="Minimum price" value={state.priceMin} onChange={(e) => patch({ priceMin: e.target.value })} />
              <input type="number" min={0} placeholder="Max" aria-label="Maximum price" value={state.priceMax} onChange={(e) => patch({ priceMax: e.target.value })} />
            </div>
          </fieldset>
          <fieldset>
            <legend>Minimum rating</legend>
            <input type="number" min={0} max={5} step={0.1} aria-label="Minimum rating" value={state.ratingMin} onChange={(e) => patch({ ratingMin: e.target.value })} />
          </fieldset>
          <fieldset>
            <legend>Release date</legend>
            <div className="range-pair">
              <input type="date" aria-label="Released from" value={state.releaseFrom} onChange={(e) => patch({ releaseFrom: e.target.value })} />
              <input type="date" aria-label="Released until" value={state.releaseTo} onChange={(e) => patch({ releaseTo: e.target.value })} />
            </div>
          </fieldset>
          <button className="btn btn-quiet" disabled={!filters} onClick={() => setState({ ...emptySearch, q: state.q, sort: state.sort })}>
            Clear {filters ? `${filters} filter${filters > 1 ? "s" : ""}` : "filters"}
          </button>
        </aside>

        <section aria-live="polite" aria-busy={result.loading}>
          {data && (
            <p className="muted" data-testid="result-count">
              {fmtNum(data.total)} {data.total === 1 ? "product" : "products"}
              {data.took_ms != null && ` · ${data.took_ms} ms`}
            </p>
          )}
          {data && data.hits.length === 0 && (
            <Empty title="No products match">
              {state.q || filters ? "Loosen a filter or check the spelling. Search tolerates small typos, but not different words." : "Nothing has been ingested yet. Upload a file or run an API source to get started."}
            </Empty>
          )}
          {data?.hits.map((h: SearchHit) => {
            const r = h.record;
            const name = String(r.name ?? "");
            return (
              <button key={h.id} className="hit" onClick={() => setOpen(h.id)} data-testid="hit">
                <span className="hit-title">
                  <Highlighted text={name} snippets={h.highlight.name} />
                </span>
                <span className="hit-price">{usd(r.price)}</span>
                <span className="hit-meta">
                  <span className="mono">{String(r.sku)}</span>
                  {r.brand != null && <span>{String(r.brand)}</span>}
                  {r.category != null && <span>{String(r.category)}</span>}
                  {typeof r.rating === "number" && <span>★ {r.rating}</span>}
                  {r.in_stock != null && <span>{r.in_stock ? "In stock" : "Out of stock"}</span>}
                  {typeof r.release_date === "string" && <span>Released {r.release_date}</span>}
                </span>
                {Array.isArray(r.tags) && <span className="hit-meta">{(r.tags as string[]).map((t) => <span className="chip" key={t}>{t}</span>)}</span>}
                {h.highlight.description && (
                  <span className="hit-snippet"><Highlighted text="" snippets={h.highlight.description} /></span>
                )}
              </button>
            );
          })}
          {data && <Pager page={state.page} size={PAGE_SIZE} total={data.total} onPage={(p) => setState((s) => ({ ...s, page: p }))} />}
        </section>
      </div>
      {open && <RecordDrawer id={open} onClose={() => setOpen(null)} />}
    </>
  );
}
