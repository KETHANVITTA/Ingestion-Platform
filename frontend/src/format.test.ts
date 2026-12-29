import { describe, expect, it } from "vitest";
import { fmtBytes, fmtDuration, fmtRelative, parseHighlight } from "./format";

describe("parseHighlight", () => {
  it("splits marked text into plain and highlighted parts without producing HTML", () => {
    expect(parseHighlight("Acme ⟦Wireless⟧ ⟦Mouse⟧ <b>3</b>")).toEqual([
      { text: "Acme ", hit: false },
      { text: "Wireless", hit: true },
      { text: " ", hit: false },
      { text: "Mouse", hit: true },
      { text: " <b>3</b>", hit: false },
    ]);
  });
  it("returns plain text untouched", () => {
    expect(parseHighlight("nothing")).toEqual([{ text: "nothing", hit: false }]);
  });
});

describe("formatters", () => {
  it("formats bytes", () => {
    expect(fmtBytes(512)).toBe("512 B");
    expect(fmtBytes(1536)).toBe("1.5 KB");
    expect(fmtBytes(5 * 1024 ** 3)).toBe("5.0 GB");
  });
  it("formats durations", () => {
    const t = "2026-01-01T00:00:00Z";
    expect(fmtDuration(t, "2026-01-01T00:00:42Z")).toBe("42s");
    expect(fmtDuration(t, "2026-01-01T00:03:05Z")).toBe("3m 5s");
    expect(fmtDuration(null, null)).toBe("–");
  });
  it("formats relative times", () => {
    const now = Date.parse("2026-01-01T00:00:00Z");
    expect(fmtRelative("2026-01-01T00:00:30Z", now)).toBe("in 30s");
    expect(fmtRelative("2025-12-31T23:55:00Z", now)).toBe("5m ago");
  });
});
