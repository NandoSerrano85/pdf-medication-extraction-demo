import { describe, expect, it } from "vitest";
import type { Outbound, OutboundDestination, SendRow } from "../types";
import { outboundNote, sendLabel, sendLine, sendQuestion, sendStatus } from "./outbound";

const row: SendRow = {
  id: "abc",
  recipient: "pharmacy",
  label: "Pharmacy",
  tries: 1,
  status: "sent",
  what: "3 medications to pharmacy.example.org",
  detail: "Accepted (answer 200).",
  fingerprint: "f",
  at: "2026-12-19T19:00:00+00:00",
  by: "Dr. Luis Ortega",
  role: "doctor",
};

const pharmacy: OutboundDestination = {
  id: "pharmacy",
  label: "Pharmacy",
  on: true,
  host: "pharmacy.example.org",
  format: "FHIR R4",
  ready: 3,
  held: 1,
  requests: 0,
  can_send: true,
  why_not: null,
  last: null,
  up_to_date: false,
};

describe("sending outward", () => {
  it("says sending is off in the server's words", () => {
    const off = { ...pharmacy, on: false, can_send: false, why_not: "Sending to the pharmacy is turned off." };
    expect(sendStatus(off)).toBe("Sending to the pharmacy is turned off.");
  });

  it("never says sent before the other side took it", () => {
    expect(sendStatus(pharmacy)).toMatch(/^Nothing has been sent to the pharmacy yet/);
    const failed = { ...pharmacy, last: { ...row, status: "failed" as const, tries: 2, detail: "Answer 503." } };
    expect(sendStatus(failed)).toMatch(/^Not sent: 3 medications/);
    expect(sendStatus(failed)).toContain("Tried 2 times");
    expect(sendLabel(failed)).toBe("Try sending to the pharmacy again");
  });

  it("says when the list changed after it was sent", () => {
    expect(sendStatus({ ...pharmacy, last: row, up_to_date: true })).toContain("Nothing has changed since.");
    expect(sendStatus({ ...pharmacy, last: row })).toContain("The list has changed since.");
    expect(sendStatus({ ...pharmacy, last: row })).toContain("Dr. Luis Ortega, Doctor");
  });

  it("asks with the patient, the count, the place and what stays behind", () => {
    const question = sendQuestion({ ...pharmacy, requests: 1 }, "Dana Hale");
    expect(question).toBe(
      "Send 3 medications and 1 prior authorization request for Dana Hale to the pharmacy at pharmacy.example.org? 1 medication held back will not be sent.",
    );
    expect(sendQuestion({ ...pharmacy, ready: 1, held: 0 }, null)).toBe(
      "Send 1 medication to the pharmacy at pharmacy.example.org?",
    );
  });

  it("keeps the nothing-is-sent note until a destination is on", () => {
    const off: Outbound = { on: false, destinations: [{ ...pharmacy, on: false }], sends: [] };
    expect(outboundNote(off, "Nothing is sent.")).toBe("Nothing is sent.");
    expect(outboundNote(undefined, "Nothing is sent.")).toBe("Nothing is sent.");
    const on: Outbound = {
      on: true,
      destinations: [pharmacy, { ...pharmacy, id: "records", label: "Records system" }],
      sends: [],
    };
    expect(outboundNote(on, "Nothing is sent.")).toContain("the pharmacy and the records system");
  });

  it("writes a log line that stands on its own", () => {
    expect(sendLine({ ...row, tries: 2 })).toMatch(
      /^Sent after 2 tries: 3 medications to pharmacy\.example\.org, pharmacy\. Accepted \(answer 200\)\. Dr\. Luis Ortega, Doctor, /,
    );
  });
});
