import { describe, expect, it } from "vitest";
import type { AuditEvent } from "../types";
import { recordLine } from "./RecordLinks";

function event(reviewer: string): AuditEvent {
  return { reviewer } as AuditEvent;
}

describe("review record line", () => {
  it("says when nobody has decided anything", () => {
    expect(recordLine([])).toContain("No decisions yet");
  });

  it("counts decisions and names each person once", () => {
    expect(recordLine([event("nurse")])).toBe("1 decision so far, by nurse.");
    expect(recordLine([event("nurse"), event("nurse"), event("adjuster")])).toBe(
      "3 decisions so far, by nurse and adjuster.",
    );
  });
});
