import { describe, expect, it } from "vitest";
import type { CaseSummary, FieldValue, Medication } from "../types";
import { formatDate, sentence } from "./format";
import { FIELD_LABELS } from "./format";
import {
  attentionFirst,
  attentionHeadline,
  attentionShort,
  confirmable,
  confirmLabel,
  filterPackets,
  flaggedFirst,
  listLine,
  medState,
  nextCase,
  packetStatus,
  pageButtons,
  pagesOf,
  quietFields,
  stepMedication,
  undoable,
  worklist,
} from "./review";

function cell(over: Partial<FieldValue> = {}): FieldValue {
  return {
    raw: "x",
    normalized: "x",
    page: 1,
    source_text: "x",
    validation_status: "accepted",
    review_required: false,
    reasons: [],
    human_status: "pending",
    ...over,
  };
}

function med(id: string, over: Partial<Medication> = {}): Medication {
  return {
    id,
    medication_name: cell(),
    dose: cell(),
    frequency: cell(),
    start_date: cell(),
    prescriber: cell(),
    source_text: "x",
    source_page: 1,
    validation_status: "accepted",
    review_required: false,
    ...over,
  };
}

function summary(case_id: string, over: Partial<CaseSummary> = {}): CaseSummary {
  return {
    case_id,
    title: case_id,
    summary: "",
    extracted: true,
    medication_count: 2,
    needs_review: 0,
    unconfirmed: 10,
    rule_flags: 0,
    set: "core",
    route: "new",
    mode: "offline",
    estimated_cost_usd: 0.01,
    hypothetical: true,
    patient: { key: null, name: null, date_of_birth: null, record_number: null },
    doctors: [],
    insurance: { insurer: null, claim_number: null, ready: 0, held: 0, complete: false },
    pharmacy: { ready: 0, held: 0, complete: false },
    ...over,
  };
}

describe("review helpers", () => {
  const flagged = med("b", {
    validation_status: "needs_review",
    review_required: true,
    start_date: cell({ raw: null, normalized: null, review_required: true, validation_status: "needs_review" }),
  });

  it("puts flagged medications first and keeps the rest in order", () => {
    expect(attentionFirst([med("a"), flagged, med("c")]).map((item) => item.id)).toEqual(["b", "a", "c"]);
  });

  it("confirms every waiting value in one go but never a flagged one", () => {
    const decisions = confirmable([med("a"), flagged]);
    expect(decisions).toHaveLength(9);
    expect(decisions.some((item) => item.medication_id === "b" && item.field === "start_date")).toBe(false);
    expect(decisions.every((item) => item.action === "approve")).toBe(true);
  });

  it("reports the state of a medication", () => {
    expect(medState(flagged)).toBe("attention");
    expect(medState(med("a"))).toBe("clean");
    const done = med("a", {
      medication_name: cell({ human_status: "approved" }),
      dose: cell({ human_status: "edited" }),
      frequency: cell({ human_status: "approved" }),
      start_date: cell({ human_status: "rejected" }),
      prescriber: cell({ human_status: "approved" }),
    });
    expect(medState(done)).toBe("confirmed");
    expect(undoable(done)).toHaveLength(5);
    expect(undoable(med("a"))).toHaveLength(0);
  });

  it("orders the worklist and finds the next unfinished packet", () => {
    const cases = [
      summary("clean"),
      summary("done", { unconfirmed: 0 }),
      summary("flagged", { needs_review: 1 }),
      summary("missing", { extracted: false, unconfirmed: 0 }),
      summary("rule", { rule_flags: 1 }),
    ];
    expect(worklist(cases).map((item) => item.case_id)).toEqual([
      "flagged",
      "rule",
      "clean",
      "missing",
      "done",
    ]);
    expect(nextCase(cases, "clean")?.case_id).toBe("flagged");
    expect(nextCase(cases, "flagged")?.case_id).toBe("rule");
    expect(nextCase([summary("only")], "only")).toBeNull();
  });

  it("writes dates and reasons for people", () => {
    expect(formatDate("2019-08-14")).toBe("Aug 14, 2019");
    expect(formatDate("sometime in May")).toBe("sometime in May");
    expect(sentence("start date not found")).toBe("Start date not found.");
  });
});

describe("changes from the usability review", () => {
  const flagged = med("b", {
    validation_status: "needs_review",
    review_required: true,
    medication_name: cell({ raw: "melatonin", normalized: "melatonin" }),
    start_date: cell({ raw: null, normalized: null, review_required: true }),
    prescriber: cell({ raw: null, normalized: null, review_required: true }),
  });

  it("says medications and values in both places", () => {
    expect(attentionHeadline(1, 2)).toEqual({
      title: "1 medication needs attention",
      values: "2 values to check",
    });
    expect(attentionHeadline(2, 1).title).toBe("2 medications need attention");
    expect(attentionShort(1, 2)).toBe("1 to review (2 values)");
    // An older server sends no count of values.
    expect(attentionShort(3, undefined)).toBe("3 to review");
  });

  it("folds only the values that need nobody", () => {
    const mixed = med("m", {
      dose: cell({ review_required: true, validation_status: "needs_review" }),
      frequency: cell({ human_status: "approved" }),
      start_date: cell({ raw: null, normalized: null }),
      prescriber: cell({ page: 3 }),
    });
    // Flagged, decided and missing values each keep a row of their own.
    expect(quietFields(mixed)).toEqual(["medication_name", "prescriber"]);
    expect(pagesOf(mixed, quietFields(mixed))).toEqual([
      { page: 1, field: "medication_name" },
      { page: 3, field: "prescriber" },
    ]);
    expect(pagesOf(med("n"), quietFields(med("n")))).toEqual([{ page: 1, field: "medication_name" }]);
  });

  it("gives the side list one short line per packet", () => {
    expect(listLine(summary("a", { needs_review: 1, flagged_values: 2 }))).toBe("1 to review (2 values)");
    expect(listLine(summary("a", { needs_review: 1, flagged_values: 2, route: "clinical_review" }))).toBe(
      "1 to review (2 values) · in clinical review",
    );
    expect(listLine(summary("a"))).toBe("Ready to confirm");
    expect(listLine(summary("a", { unconfirmed: 0, route: "ready" }))).toBe("✓ Finished · evidence ready");
    expect(listLine(summary("a", { extracted: false }))).toBe("Not processed yet");
  });

  it("lists flagged values first inside a medication", () => {
    expect(flaggedFirst(flagged)).toEqual([
      "start_date",
      "prescriber",
      "medication_name",
      "dose",
      "frequency",
    ]);
    expect(flaggedFirst(med("a"))[0]).toBe("medication_name");
  });

  it("names what the confirm button on a flagged medication confirms", () => {
    const { label, hint } = confirmLabel(flagged, FIELD_LABELS);
    expect(label).toBe("Confirm medication, dose and frequency");
    expect(hint).toContain("only the medication, dose and frequency of melatonin");
    expect(hint).toContain("2 flagged values stay open");
    expect(confirmLabel(med("a"), FIELD_LABELS).label).toBe("Confirm");
  });

  it("names every value on the confirm button, however many there are", () => {
    for (const medication of [flagged, med("a")]) {
      expect(confirmLabel(medication, FIELD_LABELS).label).not.toContain("other");
    }
  });

  it("filters the list of packets by status and by words", () => {
    const rows = [
      summary("a", { needs_review: 1, patient: { key: "q", name: "Quinn Adler", date_of_birth: null, record_number: "SYN-10044" } }),
      summary("b", { title: "Knee injury" }),
      summary("c", { unconfirmed: 0 }),
      summary("d", { extracted: false }),
    ];
    expect(rows.map(packetStatus)).toEqual(["attention", "ready", "finished", "unread"]);
    expect(filterPackets(rows, "", "attention").map((item) => item.case_id)).toEqual(["a"]);
    expect(filterPackets(rows, "adler quinn", "all").map((item) => item.case_id)).toEqual(["a"]);
    expect(filterPackets(rows, "syn-100", "all").map((item) => item.case_id)).toEqual(["a"]);
    expect(filterPackets(rows, "knee", "ready").map((item) => item.case_id)).toEqual(["b"]);
    expect(filterPackets(rows, "knee", "finished")).toEqual([]);
  });

  it("offers every page of a short packet and a window of a long one", () => {
    expect(pageButtons(4, 4)).toEqual([1, 2, 3, 4]);
    expect(pageButtons(10, 30)).toEqual([1, 0, 9, 10, 11, 0, 30]);
    expect(pageButtons(1, 30)).toEqual([1, 2, 0, 30]);
    expect(pageButtons(30, 30)).toEqual([1, 0, 29, 30]);
  });

  it("steps through medications and stops at either end", () => {
    const list = [med("a"), med("b"), med("c")];
    expect(stepMedication(list, null, 1)?.id).toBe("a");
    expect(stepMedication(list, "a", 1)?.id).toBe("b");
    expect(stepMedication(list, "c", 1)?.id).toBe("c");
    expect(stepMedication(list, "a", -1)?.id).toBe("a");
    expect(stepMedication([], null, 1)).toBeNull();
  });
});
