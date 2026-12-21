import { describe, expect, it } from "vitest";
import type { AuditEvent, MyPrescription, PrescriptionAnswer, SignOff } from "../types";
import { describeAccess } from "./AccessLog";
import { checkActions, settledLine } from "./CheckButton";
import { greetingName } from "./Home";
import { answerCount, byPacket, byPerson, orderLine, personLine } from "./MyPrescriptions";
import { answerLine } from "./PrescriberAnswer";
import { doctorLine } from "../lib/changelog";
import { signOffLine, signWarning } from "./SignOff";

const open = { key: "a", settled: false, settled_by: null, settled_at: null };
const checked = { ...open, settled: true, settled_by: "nurse", settled_at: "2026-12-17T10:00:00" };
const cleared = {
  ...checked,
  settled_by: "doctor",
  cleared: true,
  cleared_by: "Dr. Luis Ortega",
  cleared_reason: "Short taper.",
};

describe("a warning only a doctor clears", () => {
  it("lets a reviewer check and a doctor also clear", () => {
    expect(checkActions(open, true, false)).toEqual(["confirm"]);
    expect(checkActions(checked, true, false)).toEqual(["reopen"]);
    expect(checkActions(open, true, true)).toEqual(["confirm", "clear"]);
    expect(checkActions(open, false, false)).toEqual([]);
  });

  it("leaves a cleared warning to a doctor", () => {
    expect(checkActions(cleared, true, false)).toEqual([]);
    expect(checkActions(cleared, true, true)).toEqual(["restore"]);
  });

  it("says who cleared it and why", () => {
    expect(settledLine(cleared)).toBe("Cleared by Dr. Luis Ortega, Dec 17, 2026: Short taper.");
  });
});

const unsigned: SignOff = {
  signed: false,
  stale: false,
  changes_since: 0,
  by: null,
  name: null,
  at: null,
  note: null,
  waiting: 0,
  unconfirmed: 0,
  medications: 4,
  open_warnings: 0,
  can_sign: true,
};

describe("the doctor's sign-off", () => {
  it("says what it waits for", () => {
    expect(signOffLine(unsigned)).toBe("Reviewed and waiting for a doctor's sign-off.");
    expect(signOffLine({ ...unsigned, waiting: 2, can_sign: false })).toContain(
      "2 values still wait for review",
    );
    expect(signOffLine({ ...unsigned, unconfirmed: 3 })).toContain(
      "a reviewer has not confirmed 3 values",
    );
    expect(signWarning({ ...unsigned, unconfirmed: 3 })).toContain("3 values are not confirmed");
    expect(signOffLine({ ...unsigned, medications: 0, can_sign: false })).toBe(
      "There is no medication to sign off.",
    );
  });

  it("names the doctor and any warnings left open", () => {
    const signed = {
      ...unsigned,
      signed: true,
      by: "doctor",
      name: "Dr. Luis Ortega",
      at: "2026-12-17T10:00:00+00:00",
      open_warnings: 1,
    };
    expect(signOffLine(signed)).toContain("Signed off by Dr. Luis Ortega");
    expect(signOffLine(signed)).toContain("1 warning was not cleared.");
    expect(signWarning(signed)).toContain("1 history or opioid warning is not cleared");
    expect(signWarning(unsigned)).toBeNull();
  });

  it("says when a later change put it out of date", () => {
    const stale = { ...unsigned, stale: true, changes_since: 2, name: "Dr. Luis Ortega" };
    expect(signOffLine(stale)).toBe(
      "Dr. Luis Ortega signed off, then 2 changes were made. The list as it stands is not signed off.",
    );
  });
});

const answer: PrescriptionAnswer = {
  medication_id: "m1",
  key: "k",
  mine: true,
  match: "full",
  standing: "open",
  by: null,
  name: null,
  at: null,
  note: null,
};

describe("a prescriber's answer", () => {
  it("asks the named doctor and nobody else", () => {
    expect(answerLine(answer)).toBe("This order names you as prescriber. Did you write it?");
    expect(answerLine({ ...answer, match: "family" })).toContain("only the family name matches");
    expect(answerLine({ ...answer, mine: false })).toBeNull();
  });

  it("shows a dispute with its reason", () => {
    const disputed = {
      ...answer,
      mine: false,
      standing: "disputed" as const,
      name: "Dr. Luis Ortega",
      note: "Not mine.",
    };
    expect(answerLine(disputed)).toBe("Dr. Luis Ortega disputes this order: Not mine.");
  });

  it("counts and groups a doctor's own orders, open packets first", () => {
    const row = (case_id: string, standing: MyPrescription["standing"]): MyPrescription => ({
      ...answer,
      standing,
      case_id,
      case_title: case_id.toUpperCase(),
      medication_name: "metformin",
      dose: "500 mg",
      frequency: "twice daily",
      start_date: null,
      prescriber: "Dr. Luis Ortega",
      page: 1,
      unreviewed: false,
    });
    const groups = byPacket([row("a", "confirmed"), row("b", "open"), row("a", "confirmed")]);
    expect(groups.map((group) => [group.title, group.rows.length])).toEqual([
      ["B", 1],
      ["A", 2],
    ]);
    expect(orderLine(row("a", "open"))).toBe("500 mg · twice daily");
    expect(answerCount(0, 0)).toBe("None found");
    expect(answerCount(2, 3)).toBe("2 to answer, 1 answered");
    expect(answerCount(0, 3)).toBe("All 3 answered");

    // Under the patient each order is for. Packets a and c are one patient,
    // and a packet that names nobody stands alone.
    const patient = (key: string | null, name: string | null) => ({
      key,
      name,
      date_of_birth: null,
      record_number: null,
    });
    const people = byPerson(
      [row("a", "confirmed"), row("b", "open"), row("c", "open"), row("d", "confirmed")],
      [
        { case_id: "a", patient: patient("moreno", "Dana Moreno") },
        { case_id: "b", patient: patient(null, null) },
        { case_id: "c", patient: patient("moreno", "Dana Moreno") },
      ],
    );
    expect(people.map((person) => [person.name, person.open, person.packets.length])).toEqual([
      [null, 1, 1],
      ["Dana Moreno", 1, 2],
      [null, 0, 1],
    ]);
    expect(personLine(people[1])).toBe("2 orders name you, 1 to answer");
    expect(personLine(people[2])).toBe("1 order names you, all answered");
  });

  it("greets a doctor by title and surname", () => {
    expect(greetingName("Dr. Luis Ortega")).toBe("Dr. Ortega");
    expect(greetingName("Noor Nurse")).toBe("Noor");
  });
});

describe("a doctor's calls in the logs", () => {
  const event: AuditEvent = {
    id: "1",
    ts: "2026-12-17T10:00:00+00:00",
    reviewer: "doctor",
    case_id: "c",
    medication_id: null,
    field: null,
    action: "clear_warning",
    old_value: null,
    new_value: "oxycodone: dose went up",
    note: "Planned increase.",
  };

  it("reads in plain words in the change history", () => {
    expect(doctorLine(event)).toBe(
      "Cleared a warning (oxycodone: dose went up): Planned increase.",
    );
    expect(doctorLine({ ...event, action: "sign_off", new_value: "4 medication(s)", note: null })).toBe(
      "Signed off the medication list (4 medication(s))",
    );
    expect(doctorLine({ ...event, action: "edit" })).toBeNull();
  });

  it("reads in plain words in the access log", () => {
    expect(
      describeAccess({
        ts: "",
        user: "doctor",
        role: "doctor",
        action: "view_prescriptions",
        case_id: null,
        page: null,
        detail: "8 listed",
      }),
    ).toBe("doctor opened their own prescriptions (8 listed)");
  });
});
