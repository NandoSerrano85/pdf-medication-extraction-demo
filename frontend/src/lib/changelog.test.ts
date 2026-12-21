import { describe, expect, it } from "vitest";
import type { AuditEvent, Medication, SignatureCounts } from "../types";
import {
  describeEvent,
  roleLabel,
  signatureMark,
  signatureSummary,
  signerLine,
  standingEntry,
  valueEntries,
} from "./changelog";

function event(extra: Partial<AuditEvent>): AuditEvent {
  return {
    id: Math.random().toString(36),
    ts: "2026-12-17T20:00:00+00:00",
    reviewer: "nurse",
    case_id: "c",
    medication_id: "m1",
    field: "dose",
    action: "approve",
    old_value: "10 mg",
    new_value: "10 mg",
    ...extra,
  };
}

const meds = [
  { id: "m1", medication_name: { raw: "Lisinopril", normalized: "Lisinopril" } },
] as unknown as Medication[];

function counts(extra: Partial<SignatureCounts>): SignatureCounts {
  return { entries: 3, signed: 3, unsigned: 0, valid: 3, unchecked: 0, problems: 0, ok: true, ...extra };
}

describe("signed change log", () => {
  it("names the signer with their role, or the account on an older entry", () => {
    expect(signerLine(event({ signer_name: "Noor Nurse", signer_role: "clinician" }))).toBe(
      "Noor Nurse, Clinical reviewer",
    );
    expect(signerLine(event({}))).toBe("nurse");
    expect(roleLabel("doctor")).toBe("Doctor");
  });

  it("says what was done in plain words", () => {
    expect(describeEvent(event({ action: "edit", new_value: "20 mg" }), meds)).toBe(
      "Changed the dose of Lisinopril from “10 mg” to “20 mg”",
    );
    expect(describeEvent(event({ action: "approve" }), meds)).toBe(
      "Confirmed the dose of Lisinopril (“10 mg”)",
    );
    expect(
      describeEvent(event({ action: "confirm_check", field: null, new_value: "Packet check: x" }), meds),
    ).toBe("Checked against the page: Packet check: x");
  });

  it("finds the decision that stands on a value", () => {
    const first = event({ action: "approve" });
    const change = event({ action: "edit", new_value: "20 mg" });
    const other = event({ field: "frequency" });
    expect(standingEntry([first, other, change], "m1", "dose")).toBe(change);
    expect(valueEntries([first, other, change], "m1", "dose")).toEqual([first, change]);
    // Undo and starting over leave no decision standing, but the log stays.
    expect(standingEntry([first, event({ action: "undo" })], "m1", "dose")).toBeNull();
    expect(
      standingEntry([first, event({ action: "reset", medication_id: null, field: null })], "m1", "dose"),
    ).toBeNull();
  });

  it("marks a good, a missing and a failed signature", () => {
    expect(signatureMark(event({ signature_status: "valid", signature_code: "3F9A-21BC-07DE" }))).toEqual({
      mark: "ok",
      text: "Signed 3F9A-21BC-07DE",
    });
    expect(signatureMark(event({})).mark).toBe("none");
    expect(signatureMark(event({ signature_status: "altered", signature_note: "Changed" }))).toEqual({
      mark: "bad",
      text: "Changed",
    });
  });

  it("sums the log up in one sentence", () => {
    expect(signatureSummary(counts({}))).toBe("3 entries. Every signature checks out.");
    expect(signatureSummary(counts({ problems: 1, valid: 2, ok: false }))).toContain(
      "1 signature does not check out",
    );
    expect(signatureSummary(counts({ unsigned: 2, valid: 1 }))).toContain(
      "2 from before signatures were added",
    );
    expect(signatureSummary(undefined)).toBe("Nothing yet.");
  });
});

describe("patient name entries", () => {
  const entry = (action: string, old_value: string | null, new_value: string | null) =>
    ({ action, old_value, new_value }) as AuditEvent;

  it("says what the name was and what it became", () => {
    expect(describeEvent(entry("correct_patient", "Marisol Ray", "Marisol Reyes"), [])).toBe(
      "Changed the patient's name from “Marisol Ray” to “Marisol Reyes”",
    );
    expect(describeEvent(entry("correct_patient", null, "Nora Quinn"), [])).toBe(
      "Changed the patient's name from no name to “Nora Quinn”",
    );
    expect(describeEvent(entry("confirm_patient", "Colin Abara", "Colin Abara"), [])).toBe(
      "Confirmed the patient's name, “Colin Abara”",
    );
    expect(describeEvent(entry("undo_patient", "Marisol Reyes", "Marisol Ray"), [])).toContain(
      "It is “Marisol Ray” again, as read",
    );
  });
});
