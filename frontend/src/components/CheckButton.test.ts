import { describe, expect, it } from "vitest";
import type { OpioidView } from "../types";
import { countLine, settledLine } from "./CheckButton";
import { attention, findCheck } from "./Opioids";

describe("checks a reviewer settles", () => {
  it("counts what is open, then what is checked", () => {
    expect(countLine(0, 0)).toBe("Nothing to check");
    expect(countLine(2, 0)).toBe("2 to check");
    expect(countLine(2, 1)).toBe("2 to check, 1 checked");
    expect(countLine(0, 3)).toBe("All 3 checked");
  });

  it("names the person who checked", () => {
    const mark = { key: "a", settled: true, settled_by: "nurse", settled_at: "2026-12-17T10:00:00" };
    expect(settledLine(mark)).toContain("Checked against the page by nurse");
    expect(settledLine({ ...mark, settled_by: null, settled_at: null })).toBe(
      "Checked against the page by a reviewer",
    );
  });

  it("finds the check for the total and for one order, and uses the server count", () => {
    const base = { settled: false, settled_by: null, settled_at: null, text: "", page: null };
    const view = {
      level: "high",
      overlap: true,
      duration: null,
      uncounted: [],
      attention: 1,
      checks: [
        { ...base, key: "t", part: "total", medication_id: null, settled: true },
        { ...base, key: "s", part: "sedative", medication_id: "m2" },
      ],
    } as unknown as OpioidView;
    expect(findCheck(view, "total")?.key).toBe("t");
    expect(findCheck(view, "sedative", "m2")?.key).toBe("s");
    expect(findCheck(view, "duration")).toBeUndefined();
    // One of the two is settled, so one is left.
    expect(attention(view)).toBe(1);
  });
});
