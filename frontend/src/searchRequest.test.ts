import { describe, expect, it } from "vitest";
import { activeFilterCount, buildSearchRequest, emptySearch } from "./searchRequest";

describe("buildSearchRequest", () => {
  it("sends no filters and default sort for an empty state", () => {
    const r = buildSearchRequest(emptySearch);
    expect(r).toEqual({ filters: [], sort: [], page: 1, size: 20, facets: true });
  });

  it("builds multi-value, equality, numeric range and date range filters", () => {
    const r = buildSearchRequest({
      ...emptySearch,
      q: "  mouse ",
      brands: ["Acme", "Globex"],
      categories: ["electronics"],
      inStock: "false",
      priceMin: "10",
      priceMax: "99.5",
      ratingMin: "4",
      releaseFrom: "2023-01-01",
      releaseTo: "2023-12-31",
      sort: "price_desc",
      page: 3,
    });
    expect(r.q).toBe("mouse");
    expect(r.page).toBe(3);
    expect(r.sort).toEqual([{ field: "price", order: "desc" }]);
    expect(r.filters).toEqual([
      { field: "category", op: "in", value: ["electronics"] },
      { field: "brand", op: "in", value: ["Acme", "Globex"] },
      { field: "in_stock", op: "eq", value: false },
      { field: "price", op: "range", gte: 10, lte: 99.5 },
      { field: "rating", op: "range", gte: 4 },
      { field: "release_date", op: "range", gte: "2023-01-01", lte: "2023-12-31" },
    ]);
  });

  it("ignores blank or non-numeric range inputs", () => {
    const r = buildSearchRequest({ ...emptySearch, priceMin: "", priceMax: "abc" });
    expect(r.filters).toEqual([]);
  });

  it("counts active filters but not the query", () => {
    expect(activeFilterCount({ ...emptySearch, q: "x", brands: ["A"], priceMin: "5" })).toBe(2);
  });
});
