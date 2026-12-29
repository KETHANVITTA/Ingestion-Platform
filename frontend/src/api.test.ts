import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, parseErrorDetail } from "./api";

afterEach(() => vi.restoreAllMocks());

const respond = (status: number, body: unknown) =>
  vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(body === null ? null : JSON.stringify(body), { status }));

describe("parseErrorDetail", () => {
  it("handles string, list and pydantic style details", () => {
    expect(parseErrorDetail({ detail: "nope" }, 400)).toEqual(["nope"]);
    expect(parseErrorDetail({ detail: ["a", "b"] }, 422)).toEqual(["a", "b"]);
    expect(parseErrorDetail({ detail: [{ loc: ["body", "name"], msg: "Field required" }] }, 422)).toEqual(["name: Field required"]);
    expect(parseErrorDetail(null, 500)).toEqual(["Request failed (500)"]);
  });
});

describe("api client", () => {
  it("returns parsed JSON and sends JSON bodies", async () => {
    const spy = respond(200, { total: 0, hits: [] });
    await api.search({ filters: [], sort: [], page: 1, size: 20, facets: true });
    const [url, init] = spy.mock.calls[0];
    expect(url).toBe("/api/search");
    expect((init as RequestInit).method).toBe("POST");
    expect(new Headers((init as RequestInit).headers).get("Content-Type")).toBe("application/json");
  });

  it("builds query strings and skips empty values", async () => {
    const spy = respond(200, { items: [], total: 0, page: 1, size: 25 });
    await api.jobs.list({ status: "dead", page: 2, size: 25 });
    expect(spy.mock.calls[0][0]).toBe("/api/jobs?status=dead&page=2&size=25");
    await api.failures.list({ job_id: undefined, status: "" });
    expect(spy.mock.calls[1][0]).toBe("/api/failures");
  });

  it("raises ApiError with the server's details", async () => {
    respond(422, { detail: ["mapping target 'x' is not a mappable canonical field"] });
    await expect(api.sources.create({} as never)).rejects.toMatchObject({ status: 422, message: expect.stringContaining("mappable") });
  });

  it("handles 204 and unreachable servers", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(null, { status: 204 }));
    await expect(api.sources.remove("1")).resolves.toBeUndefined();
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new TypeError("network"));
    const err = await api.stats().catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.status).toBe(0);
  });
});
