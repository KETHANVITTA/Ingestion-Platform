import { describe, expect, it } from "vitest";
import { emptyDraft, newRule, toBody, validateDraft } from "./sourceForm";

describe("source form", () => {
  it("builds a file source body, dropping empty mapping rows", () => {
    const d = { ...emptyDraft(), name: " Supplier A ", rules: [newRule({ target: "sku", source: "Item Code" }), newRule(), newRule({ target: "weight_unit", default: "lb" })] };
    const b = toBody(d);
    expect(b.name).toBe("Supplier A");
    expect(b.api_config).toBeNull();
    expect(b.schedule_enabled).toBe(false);
    expect(b.mapping_rules).toEqual([
      { target_field: "sku", source_path: "Item Code", default: null, transforms: [] },
      { target_field: "weight_unit", source_path: null, default: "lb", transforms: [] },
    ]);
    expect(b.dedupe).toEqual({ exact_keys: ["sku"], fuzzy: null, merge_prefer: "incoming" });
  });

  it("builds an API source with headers, pagination, rate limit and interval schedule", () => {
    const d = {
      ...emptyDraft("api"),
      name: "API",
      url: "https://x.test/p",
      headers: [{ key: "X-Key", value: "env:K" }, { key: " ", value: "ignored" }],
      pagType: "page" as const,
      pageSize: "25",
      rps: "4",
      scheduleEnabled: true,
      intervalSeconds: "600",
      fuzzyOn: true,
      fuzzyThreshold: "92",
    };
    const b = toBody(d);
    expect(b.api_config?.headers).toEqual({ "X-Key": "env:K" });
    expect(b.api_config?.pagination).toMatchObject({ type: "page", page_size: 25 });
    expect(b.api_config?.rate_limit.requests_per_second).toBe(4);
    expect(b.schedule_interval_seconds).toBe(600);
    expect(b.schedule_cron).toBeNull();
    expect(b.dedupe.fuzzy).toEqual({ fields: ["name"], threshold: 92, block_on: ["brand"] });
  });

  it("never schedules a file source", () => {
    expect(toBody({ ...emptyDraft("file"), name: "x", scheduleEnabled: true }).schedule_enabled).toBe(false);
  });

  it("validates the obvious mistakes before submitting", () => {
    expect(validateDraft(emptyDraft())).toContain("Give the source a name.");
    const d = { ...emptyDraft("api"), name: "a", url: "ftp://x", exactKeys: [] as string[] };
    const errs = validateDraft(d);
    expect(errs.some((e) => e.includes("http://"))).toBe(true);
    expect(errs.some((e) => e.includes("matching key"))).toBe(true);
    const twice = { ...emptyDraft(), name: "a", rules: [newRule({ target: "sku", source: "a" }), newRule({ target: "sku", source: "b" })] };
    expect(validateDraft(twice)).toContain('"sku" is mapped twice.');
    const empty = { ...emptyDraft(), name: "a", rules: [newRule({ target: "name" })] };
    expect(validateDraft(empty).some((e) => e.includes("needs a source field"))).toBe(true);
    const cron = { ...emptyDraft("api"), name: "a", url: "https://x", scheduleEnabled: true, scheduleMode: "cron" as const, cron: "* *" };
    expect(validateDraft(cron).some((e) => e.includes("five fields"))).toBe(true);
  });
});
