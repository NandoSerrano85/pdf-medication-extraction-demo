import { describe, expect, it } from "vitest";
import type { DrugHistory, HistoryEvent } from "../types";
import {
  checkSummary,
  eventDate,
  findCheck,
  opensByDefault,
  regimen,
  settledLine,
  summaryLine,
} from "./History";

function event(kind: HistoryEvent["kind"], label: string, dose: string | null): HistoryEvent {
  return {
    kind,
    label,
    date: "2025-03-10",
    date_basis: "stated",
    dose,
    frequency: null,
    earlier_dose: null,
    earlier_frequency: null,
    prescriber: null,
    page: 1,
    source_text: "",
    basis: "stated",
    wording: null,
    draft: false,
    note: null,
    check: [],
    also: [],
  };
}

function drug(events: HistoryEvent[], extra: Partial<DrugHistory> = {}): DrugHistory {
  return {
    name: "oxycodone",
    status: "active",
    current: null,
    changes: 0,
    needs_check: false,
    conflicts: [],
    medication_ids: [],
    events,
    checks: [],
    ...extra,
  };
}

describe("medication history", () => {
  it("reads a drug's line in order", () => {
    const line = summaryLine(
      drug([
        event("started", "Started", "5 mg"),
        event("raised", "Raised", "10 mg"),
        event("stopped", "Stopped", null),
      ]),
    );
    expect(line).toBe("Started 5 mg → Raised 10 mg → Stopped");
  });

  it("opens what changed or needs a check and keeps the rest on one line", () => {
    expect(opensByDefault(drug([]))).toBe(false);
    expect(opensByDefault(drug([], { changes: 1 }))).toBe(true);
    expect(opensByDefault(drug([], { needs_check: true }))).toBe(true);
  });

  it("writes doses and dates in plain words", () => {
    expect(regimen("5 mg", "at bedtime")).toBe("5 mg at bedtime");
    expect(regimen("5 mg", null)).toBe("5 mg");
    expect(eventDate(event("started", "Started", "5 mg"))).toBe("Mar 10, 2025");
    expect(eventDate({ ...event("listed", "Listed", "5 mg"), date: null })).toBe("No date");
  });
});

describe("history checks", () => {
  const open = {
    key: "a".repeat(16),
    text: "No page says the dose was changed.",
    page: 4,
    settled: false,
    settled_by: null,
    settled_at: null,
  };
  const settled = { ...open, settled: true, settled_by: "nurse", settled_at: "2026-12-16T10:00:00+00:00" };

  it("finds the check behind a line by its wording and page", () => {
    const item = drug([], { checks: [open] });
    expect(findCheck(item, open.text, 4)).toBe(open);
    expect(findCheck(item, open.text, 5)).toBeUndefined();
    expect(findCheck(item, open.text, null)).toBeUndefined();
  });
  it("names who settled a check", () => {
    expect(settledLine(settled)).toBe("Checked against the page by nurse, Dec 16, 2026");
  });
  it("counts what is open before what is settled", () => {
    const base = { case_id: "c", note: "", drug_count: 1, change_count: 0, check_count: 0, drugs: [] };
    expect(checkSummary({ ...base, open_checks: 2, settled_checks: 0 })).toBe("2 to check");
    expect(checkSummary({ ...base, open_checks: 2, settled_checks: 1 })).toBe(
      "2 to check, 1 checked",
    );
    expect(checkSummary({ ...base, open_checks: 0, settled_checks: 3 })).toBe("All 3 checked");
    expect(checkSummary({ ...base, open_checks: 0, settled_checks: 0 })).toBe("Nothing to check");
  });
});
