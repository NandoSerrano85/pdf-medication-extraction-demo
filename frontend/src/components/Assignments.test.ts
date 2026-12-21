import { describe, expect, it } from "vitest";
import type { AssignablePerson, AssignmentRow } from "../api";
import { accountActions, accountLine } from "./Accounts";
import { assignedLine, personLabel, rowFacts, unassignedLine } from "./Assignments";
import { abilities } from "../lib/profile";

const people: AssignablePerson[] = [
  { username: "nina", name: "Nina Nurse", role: "clinician", sees_all: false, patients: 1 },
  { username: "adam", name: "Adam Adjuster", role: "adjuster", sees_all: false, patients: 0 },
];
const row: AssignmentRow = {
  id: "patient:marisol reyes",
  kind: "patient",
  name: "Marisol Reyes",
  title: null,
  date_of_birth: "1960-01-02",
  record_number: "SYN-1",
  packets: 2,
  people: ["nina"],
  packet_people: { adam: 1 },
};

describe("who sees which patient", () => {
  it("names a person with their role, and falls back to the username", () => {
    expect(personLabel("nina", people)).toBe("Nina Nurse (Clinical reviewer)");
    expect(personLabel("gone", people)).toBe("gone");
  });

  it("says what is known about a patient and counts packets", () => {
    expect(rowFacts(row)).toBe("Record SYN-1 · born 1960-01-02 · 2 packets");
    expect(rowFacts({ ...row, record_number: null, date_of_birth: null, packets: 1 })).toBe("1 packet");
  });

  it("says who is assigned, and when nobody is", () => {
    expect(assignedLine(row, people)).toBe(
      "Assigned to Nina Nurse (Clinical reviewer), Adam Adjuster (Adjuster) for 1 of 2 packets",
    );
    expect(assignedLine({ ...row, people: [], packet_people: {} }, people)).toBe("Nobody is assigned");
  });

  it("counts the patients nobody is assigned to", () => {
    expect(unassignedLine({ total: 40, unassigned: 12 })).toBe("12 of 40 not assigned");
    expect(unassignedLine({ total: 40, unassigned: 0 })).toBe("All 40 assigned");
    expect(unassignedLine({ total: 0, unassigned: 0 })).toBe("No patients yet");
  });
});

describe("accounts and seeing all patients", () => {
  const account = { username: "nina", name: "Nina Nurse", role: "clinician", second_step: true, locked: false };

  it("says whether an account sees all patients", () => {
    expect(accountLine({ ...account, sees_all: false })).toContain("sees assigned patients only");
    expect(accountLine({ ...account, sees_all: true })).toContain("sees all patients");
    expect(accountLine({ ...account, role: "admin", sees_all: true })).not.toContain("patients");
  });

  it("offers the switch to a nurse and never to an admin", () => {
    expect(accountActions({ ...account, sees_all: false }, "boss")).toContain("all_patients");
    expect(accountActions({ ...account, sees_all: true }, "boss")).toContain("assigned_only");
    const admin = accountActions({ ...account, role: "admin", sees_all: true }, "boss");
    expect(admin).not.toContain("assigned_only");
    expect(accountActions({ ...account, sees_all: false }, "nina")).not.toContain("disable");
    expect(accountActions({ ...account, disabled: true }, "boss")).toEqual(["enable", "remove"]);
  });

  it("tells a person on their profile that they see assigned patients only", () => {
    expect(abilities({ permissions: ["view"], sees_all: false }).cannot[0]).toBe(
      "See a patient who is not assigned to you",
    );
    expect(abilities({ permissions: ["view"], sees_all: true }).can).toContain("See every patient");
  });
});
