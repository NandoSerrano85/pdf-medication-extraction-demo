import { describe, expect, it } from "vitest";
import type { OpioidView } from "../types";
import { amount, attention, totalLine } from "./Opioids";

function view(extra: Partial<OpioidView> = {}): OpioidView {
  return {
    note: "",
    applies: true,
    caution_at: 50,
    high_above: 90,
    total_mme: 15,
    level: "below",
    as_needed_counted: false,
    lines: [],
    uncounted: [],
    sedatives: [],
    overlap: false,
    duration: null,
    over_time: [],
    peak: null,
    ...extra,
  };
}

describe("opioid and sedative section", () => {
  it("shows totals without a trailing zero", () => {
    expect(amount(15)).toBe("15");
    expect(amount(22.5)).toBe("22.5");
  });

  it("says which mark the total sits against", () => {
    expect(totalLine(view())).toBe("Below the reassess mark of 50");
    expect(totalLine(view({ level: "caution", total_mme: 60 }))).toBe(
      "At or above the reassess mark of 50",
    );
    expect(totalLine(view({ level: "high", total_mme: 120 }))).toBe(
      "Above the high-dose mark of 90",
    );
  });

  it("counts what needs a person", () => {
    expect(attention(view())).toBe(0);
    const duration = {
      first_date: "2025-03-10",
      first_page: 2,
      last_date: "2025-09-15",
      still_taking: true,
      days: 189,
      threshold: 90,
      over: true,
    };
    expect(attention(view({ level: "high", overlap: true, duration }))).toBe(3);
  });
});
