import type { SearchFilter, SearchRequest } from "./types";

export const PAGE_SIZE = 20;

export type SortKey = "relevance" | "price_asc" | "price_desc" | "rating_desc" | "newest" | "name_asc";

export const SORTS: { id: SortKey; label: string }[] = [
  { id: "relevance", label: "Best match" },
  { id: "price_asc", label: "Price, low to high" },
  { id: "price_desc", label: "Price, high to low" },
  { id: "rating_desc", label: "Rating" },
  { id: "newest", label: "Newest release" },
  { id: "name_asc", label: "Name A–Z" },
];

export interface SearchState {
  q: string;
  categories: string[];
  brands: string[];
  tags: string[];
  currencies: string[];
  inStock: "any" | "true" | "false";
  priceMin: string;
  priceMax: string;
  ratingMin: string;
  releaseFrom: string;
  releaseTo: string;
  sort: SortKey;
  page: number;
}

export const emptySearch: SearchState = {
  q: "",
  categories: [],
  brands: [],
  tags: [],
  currencies: [],
  inStock: "any",
  priceMin: "",
  priceMax: "",
  ratingMin: "",
  releaseFrom: "",
  releaseTo: "",
  sort: "relevance",
  page: 1,
};

const num = (s: string): number | undefined => {
  if (s.trim() === "") return undefined;
  const n = Number(s);
  return Number.isFinite(n) ? n : undefined;
};

function range(field: string, gte?: unknown, lte?: unknown): SearchFilter[] {
  if (gte === undefined && lte === undefined) return [];
  const f: SearchFilter = { field, op: "range" };
  if (gte !== undefined) f.gte = gte;
  if (lte !== undefined) f.lte = lte;
  return [f];
}

/** Translate UI state into the POST /api/search body. Pure, so it is unit-tested. */
export function buildSearchRequest(s: SearchState, size: number = PAGE_SIZE): SearchRequest {
  const filters: SearchFilter[] = [];
  const multi = (field: string, values: string[]) => {
    if (values.length) filters.push({ field, op: "in", value: values });
  };
  multi("category", s.categories);
  multi("brand", s.brands);
  multi("tags", s.tags);
  multi("currency", s.currencies);
  if (s.inStock !== "any") filters.push({ field: "in_stock", op: "eq", value: s.inStock === "true" });
  filters.push(...range("price", num(s.priceMin), num(s.priceMax)));
  filters.push(...range("rating", num(s.ratingMin), undefined));
  filters.push(...range("release_date", s.releaseFrom || undefined, s.releaseTo || undefined));

  const sortMap: Record<SortKey, SearchRequest["sort"]> = {
    relevance: [],
    price_asc: [{ field: "price", order: "asc" }],
    price_desc: [{ field: "price", order: "desc" }],
    rating_desc: [{ field: "rating", order: "desc" }],
    newest: [{ field: "release_date", order: "desc" }],
    name_asc: [{ field: "name", order: "asc" }],
  };
  const q = s.q.trim();
  return {
    ...(q ? { q } : {}),
    filters,
    sort: sortMap[s.sort],
    page: s.page,
    size,
    facets: true,
  };
}

export function activeFilterCount(s: SearchState): number {
  const b = buildSearchRequest({ ...s, q: "" });
  return b.filters.length;
}
