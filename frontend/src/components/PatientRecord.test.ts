import { describe, expect, it } from "vitest";
import type { PatientRecordView } from "../types";
import { changeLine, mergeQuestion, recordLine } from "./PatientRecord";

const other = {
  id: "pt-000000000001",
  name: "Marisol Ray",
  date_of_birth: null,
  record_numbers: ["MRN 9000"],
  packets: 1,
};
const own: PatientRecordView = {
  id: "pt-000000000002",
  name: "Marisol Reyes",
  date_of_birth: "03/04/1961",
  record_numbers: [],
  packets: 2,
  placed: false,
  can_change: true,
  suggestions: [],
  changes: [],
};

describe("patient record", () => {
  it("says what is known about another record and what is not", () => {
    expect(recordLine(other)).toBe("No date of birth · Record number MRN 9000 · 1 packet");
    expect(recordLine({ ...other, date_of_birth: "03/04/1961 (fictional)", record_numbers: [], packets: 4 })).toBe(
      "Born 03/04/1961 · No record number · 4 packets",
    );
  });

  it("says what a merge does before it is done", () => {
    expect(mergeQuestion(other, own)).toBe(
      "Merge Marisol Ray (1 packet) into Marisol Reyes? They become one patient with 3 packets. " +
        "Anyone assigned to either will see all of them. You can undo this.",
    );
  });

  it("names the person who made a change", () => {
    const change = { id: "pa-1", kind: "merge" as const, text: "", by: "nina", by_name: "Nina Nurse", at: "x", packets: 1 };
    expect(changeLine(change)).toBe("Nina Nurse, x");
    expect(changeLine({ ...change, by_name: null })).toBe("nina, x");
  });
});
