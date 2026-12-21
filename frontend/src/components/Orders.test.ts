import { describe, expect, it } from "vitest";
import { describeEvent } from "../lib/changelog";
import type { AuditEvent, PriorAuthItem } from "../types";
import { missingFromRequest, priorAuthLine } from "./PriorAuth";
import { missingFromOrder, today } from "./WriteOrder";

const order = { medication_name: "Metformin", dose: "500 mg", frequency: "twice daily", start_date: "2026-12-19" };

describe("a new order", () => {
  it("starts on today's date in the person's own time zone", () => {
    expect(today(new Date(2026, 0, 5, 23, 30))).toBe("2026-01-05");
  });

  it("asks for what is missing before anything is sent", () => {
    expect(missingFromOrder(order)).toBeNull();
    expect(missingFromOrder({ ...order, medication_name: " " })).toMatch(/name/);
    expect(missingFromOrder({ ...order, dose: "500" })).toMatch(/unit/);
    expect(missingFromOrder({ ...order, frequency: "" })).toMatch(/how often/);
    expect(missingFromOrder({ ...order, start_date: "" })).toMatch(/start date/);
  });
});

const item: PriorAuthItem = {
  medication_id: "m1",
  medication_name: "metformin",
  status: "prepared",
  held: [],
  start: { urgency: "standard", reason: "", tried: "", diagnosis: "", quantity: "" },
  request: { by: "nurse", name: "Noor Nurse", role: "clinician", at: "2026-12-19T15:00:00+00:00", urgency: "standard" },
};

describe("a prior authorization request", () => {
  it("says who prepared it and that it was not sent", () => {
    const line = priorAuthLine(item) ?? "";
    expect(line).toContain("prepared by Noor Nurse, Clinical reviewer");
    expect(line).toMatch(/Not sent\.$/);
    expect(priorAuthLine({ ...item, request: { ...item.request!, urgency: "urgent" } })).toMatch(/^Urgent prior/);
  });

  it("says so when the order changed or a value waits again", () => {
    expect(priorAuthLine({ ...item, status: "out_of_date" })).toMatch(/out of date/);
    expect(priorAuthLine({ ...item, held: ["Dose is waiting for review"] })).toMatch(/waiting for review again/);
    expect(priorAuthLine({ ...item, status: "none", request: null })).toBeNull();
  });

  it("needs a reason of at least a sentence", () => {
    expect(missingFromRequest({ ...item.start, reason: "needed" })).toMatch(/why/);
    expect(missingFromRequest({ ...item.start, reason: "Not controlled on diet alone." })).toBeNull();
  });
});

describe("the change log", () => {
  const event = (action: string, extra: Partial<AuditEvent> = {}) =>
    ({ id: "1", ts: "", reviewer: "doctor", case_id: "c", medication_id: "m1", field: null, action, old_value: null, new_value: null, ...extra }) as AuditEvent;

  it("words orders and requests in plain language", () => {
    expect(describeEvent(event("add_order", { new_value: "metformin 500 mg twice daily" }), [])).toBe(
      "Wrote a new order (metformin 500 mg twice daily)",
    );
    expect(describeEvent(event("cancel_order", { old_value: "metformin 500 mg", note: "By mistake" }), [])).toBe(
      "Removed an order written in the app (metformin 500 mg): By mistake",
    );
    expect(describeEvent(event("prepare_prior_auth", { new_value: "metformin 500 mg" }), [])).toMatch(
      /^Prepared a prior authorization request for metformin 500 mg/,
    );
    expect(describeEvent(event("withdraw_prior_auth", { new_value: "metformin 500 mg" }), [])).toMatch(/^Took back/);
  });
});
