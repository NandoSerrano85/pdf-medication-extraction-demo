import { describe, expect, it } from "vitest";
import type { HandoffPacket } from "../types";
import { copyLogged, exportLine, handoffText, readyLine, valueText } from "./handoff";

const packet: HandoffPacket = {
  id: "insurance",
  label: "Insurance",
  purpose: "",
  fields: [
    { key: "medication_name", label: "Medication" },
    { key: "dose", label: "Dose" },
    { key: "start_date", label: "Start date" },
  ],
  cites_page: true,
  left_out: [],
  facts: [{ label: "Patient", value: "Morgan Hale", page: 1, source_text: "" }],
  missing_facts: [],
  ready: [
    {
      medication_id: "m1",
      values: { medication_name: "lisinopril", dose: "10 mg", start_date: "2024-01-15" },
      page: 3,
    },
    { medication_id: "m2", values: { medication_name: "aspirin", dose: "81 mg", start_date: null }, page: 3 },
  ],
  held: [{ medication_id: "m3", medication_name: "melatonin", reasons: ["Dose is missing"], page: 2 }],
  removed: [],
  flags: [],
  complete: false,
};

describe("readyLine", () => {
  it("counts what is ready against everything on the case", () => {
    expect(readyLine(packet)).toBe("2 of 3 ready");
    expect(readyLine({ ...packet, held: [] })).toBe("All 2 ready");
    expect(readyLine({ ...packet, ready: [], held: [] })).toBe("Nothing to send");
  });
});

describe("valueText", () => {
  it("reads a date in words and says when a value is absent", () => {
    expect(valueText("start_date", "2024-01-15")).toBe("Jan 15, 2024");
    expect(valueText("start_date", null)).toBe("Not in the document");
  });
});

describe("handoffText", () => {
  const text = handoffText(packet, "Hale hypertension");
  it("lists the ready medications with their page", () => {
    expect(text).toContain("For the insurance: Hale hypertension");
    expect(text).toContain("Patient: Morgan Hale");
    expect(text).toContain("1. lisinopril");
    expect(text).toContain("   Start date: Jan 15, 2024");
    expect(text).toContain("   Source: page 3");
  });
  it("counts a held medication without naming its values", () => {
    expect(text).not.toContain("melatonin");
    expect(text).toContain("1 more medication is still being checked");
  });
  it("leaves the page out for a recipient that does not get citations", () => {
    expect(handoffText({ ...packet, cites_page: false }, "x")).not.toContain("Source: page");
  });
});

describe("exportLine", () => {
  it("says how many went, to whom, and what was left behind", () => {
    const line = exportLine("Copied", packet, new Date(2026, 0, 5, 14, 7));
    expect(line).toMatch(/^Copied 2 medications for the insurance at /);
    expect(line).toMatch(/ 1 held back, not included\.$/);
  });
  it("leaves the held-back part out when nothing is held", () => {
    const line = exportLine("Downloaded", { ...packet, held: [] }, new Date(2026, 0, 5, 14, 7));
    expect(line).toMatch(/^Downloaded 2 medications for the insurance at [^.]*\.$/);
  });
});

describe("tall man letters in a hand-off", () => {
  it("are used for a look-alike name in the list and in the copied text", () => {
    expect(valueText("medication_name", "prednisone")).toBe("predniSONE");
    const copy = handoffText(
      {
        ...packet,
        ready: [{ medication_id: "m9", values: { medication_name: "tramadol" }, page: 1 }],
      },
      "Case",
    );
    expect(copy).toContain("1. traMADol");
  });
});

describe("copyLogged", () => {
  function clipboard(fail = false) {
    const written: string[] = [];
    return {
      written,
      writeText: async (text: string) => {
        if (fail) throw new Error("blocked");
        written.push(text);
      },
    };
  }

  it("writes the access log entry before anything reaches the clipboard", async () => {
    const board = clipboard();
    const order: string[] = [];
    const result = await copyLogged(
      "list",
      async () => {
        order.push(`log, clipboard holds ${board.written.length}`);
      },
      board,
    );
    expect(result).toBe("copied");
    expect(order).toEqual(["log, clipboard holds 0"]);
    expect(board.written).toEqual(["list"]);
  });

  it("copies nothing when the log entry cannot be saved", async () => {
    const board = clipboard();
    const result = await copyLogged(
      "list",
      async () => {
        throw new Error("offline");
      },
      board,
    );
    expect(result).toBe("not_logged");
    expect(board.written).toEqual([]);
  });

  it("says so when the log was saved but the browser refused the copy", async () => {
    const result = await copyLogged("list", async () => undefined, clipboard(true));
    expect(result).toBe("blocked");
  });
});
