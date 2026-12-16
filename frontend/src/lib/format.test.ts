import { describe, expect, it } from "vitest";
import { fieldText, formatTokens, formatUsd, previewLine } from "./format";

describe("formatUsd", () => {
  it("shows cents for ordinary amounts and extra digits for fractions of a cent", () => {
    expect(formatUsd(0)).toBe("$0.00");
    expect(formatUsd(1.2)).toBe("$1.20");
    expect(formatUsd(0.0042)).toBe("$0.0042");
  });
});

describe("formatTokens", () => {
  it("groups thousands", () => {
    expect(formatTokens(12345)).toBe("12,345");
  });
});

describe("fieldText", () => {
  it("prefers the normalized value", () => {
    expect(fieldText("dose", "10mg", "10 mg")).toBe("10 mg");
    expect(fieldText("dose", null, null)).toBe("");
  });
  it("spells out the month of a date", () => {
    expect(fieldText("start_date", "8/14/19", "2019-08-14")).toBe("Aug 14, 2019");
  });
  it("writes look-alike drug names in tall man letters, and only drug names", () => {
    expect(fieldText("medication_name", "Hydroxyzine", "hydroxyzine")).toBe("hydrOXYzine");
    expect(fieldText("medication_name", "Sertraline", "sertraline")).toBe("sertraline");
    expect(fieldText("prescriber", "Dr. Quinine", null)).toBe("Dr. Quinine");
  });
});

describe("previewLine", () => {
  it("shows what a typed date will be saved as", () => {
    expect(previewLine("start_date", " 3/4/2024 ", { value: "3/4/2024", normalized: "2024-03-04" })).toBe(
      "Will be saved as Mar 4, 2024. ",
    );
  });
  it("says nothing when the text is saved as typed", () => {
    expect(previewLine("dose", "10 mg", { value: "10 mg", normalized: "10 mg" })).toBe("");
  });
  it("says nothing while the answer is for older text", () => {
    expect(previewLine("dose", "10 m", { value: "10", normalized: "10" })).toBe("");
    expect(previewLine("dose", "10 mg", null)).toBe("");
  });
  it("warns when the text is not recognized", () => {
    expect(previewLine("start_date", "soon", { value: "soon", normalized: null })).toBe(
      "This is not read as a date. It will be saved exactly as typed. ",
    );
  });
});
