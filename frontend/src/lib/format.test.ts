import { describe, expect, it } from "vitest";
import { displayValue, formatTokens, formatUsd, pageKindLabel } from "./format";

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

describe("pageKindLabel", () => {
  it("names each way a page was read in plain words", () => {
    expect(pageKindLabel("text")).toBe("Typed page");
    expect(pageKindLabel("ocr")).toBe("Scanned page");
    expect(pageKindLabel("handwriting")).toBe("Handwritten page");
  });
});

describe("displayValue", () => {
  it("prefers the normalized value", () => {
    expect(displayValue("10mg", "10 mg")).toBe("10 mg");
    expect(displayValue(null, null)).toBe("—");
  });
});
