import { describe, expect, it } from "vitest";
import type { PatientNameView } from "../types";
import { decidedLine, nameTitle, optionLabel } from "./PatientName";

const view: PatientNameView = {
  status: "check",
  name: "Marisol Ray",
  read: {
    value: "Marisol Ray",
    page: 1,
    source_text: "a note for Marisol Ray's.",
    how: "as heard in the recording",
    kind: "voice",
    pages: 1,
  },
  reasons: ["It was heard in a recording, so the spelling is a guess."],
  options: [
    { value: "Marisol Ray", note: "As heard in the recording", source: "read", page: 1 },
    { value: "Marisol Reyes", note: "On 1 other packet", source: "on_file" },
  ],
  decision: null,
  read_the_same: [],
};

describe("patient name", () => {
  it("names each choice by what it does", () => {
    expect(view.options.map(optionLabel)).toEqual(["Confirm Marisol Ray", "Use Marisol Reyes"]);
  });

  it("has a headline for each state", () => {
    expect(nameTitle(view)).toBe("Check the patient's name");
    expect(nameTitle({ ...view, status: "missing", name: null, read: null })).toBe(
      "No patient name was found in this packet",
    );
    expect(nameTitle({ ...view, status: "clear" })).toBe("Patient name");
  });

  it("says who chose the name, when, and what the software had read", () => {
    const decision = {
      name: "Marisol Reyes",
      read: "Marisol Ray" as string | null,
      action: "corrected" as const,
      by: "nurse",
      by_name: "Noor Nurse",
      at: "2026-12-18T19:30:00+00:00",
    };
    const corrected = decidedLine({ ...view, status: "decided", decision });
    expect(corrected).toContain("Corrected by Noor Nurse");
    expect(corrected).toContain("The software read Marisol Ray.");
    const typed = decidedLine({ ...view, status: "decided", decision: { ...decision, read: null } });
    expect(typed).toContain("The software found no name.");
    const confirmed = decidedLine({
      ...view,
      status: "decided",
      decision: { ...decision, action: "confirmed", name: "Marisol Ray", by_name: null },
    });
    expect(confirmed).toMatch(/^Confirmed by nurse, /);
    expect(confirmed).not.toContain("software");
    expect(decidedLine(view)).toBe("");
  });
});
