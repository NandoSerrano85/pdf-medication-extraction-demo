import { describe, expect, it } from "vitest";
import type { CaseSummary } from "../types";
import {
  byDoctor,
  byInsurer,
  byPatient,
  patientPackets,
  firstTile,
  homeKind,
  homeTiles,
  workBars,
  plainWritten,
  sendLine,
  unassigned,
  waitingOn,
} from "./people";

function packet(case_id: string, over: Partial<CaseSummary> = {}): CaseSummary {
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

const moreno = { key: "dana moreno", name: "Dana Moreno", date_of_birth: "1982-02-17", record_number: "SYN-1" };
const nair = { key: "priya nair", name: "Dr. Priya Nair", requesting: true, medication_count: 3, needs_review: 1 };
const webb = { key: "marcus webb", name: "Dr. Marcus Webb", requesting: false, medication_count: 2, needs_review: 0 };

describe("grouping packets by who they connect", () => {
  const cases = [
    packet("a", {
      patient: moreno,
      doctors: [nair],
      needs_review: 1,
      insurance: { insurer: "Cascade Fund", claim_number: "C-1", ready: 2, held: 1, complete: false },
    }),
    packet("b", { patient: moreno, doctors: [nair, webb] }),
    packet("c"),
    packet("d"),
  ];

  it("puts two packets for one patient together, with all their doctors", () => {
    const groups = byPatient(cases);
    const dana = groups.find((group) => group.name === "Dana Moreno");
    expect(dana?.cases.map((item) => item.case_id)).toEqual(["a", "b"]);
    expect(dana?.doctors.map((doctor) => doctor.name)).toEqual(["Dr. Priya Nair", "Dr. Marcus Webb"]);
    expect(dana?.insurers).toEqual(["Cascade Fund"]);
  });

  it("never joins two packets that name no patient", () => {
    const unnamed = byPatient(cases).filter((group) => group.name === null);
    expect(unnamed).toHaveLength(2);
  });

  it("lists a doctor once with every packet and patient of theirs", () => {
    const doctors = byDoctor(cases);
    expect(doctors[0].name).toBe("Dr. Priya Nair");
    expect(doctors[0].cases).toHaveLength(2);
    expect(doctors[0].medication_count).toBe(6);
    expect(doctors[0].patients).toEqual(["Dana Moreno"]);
  });

  it("keeps packets with no insurer written apart from named insurers, last", () => {
    const insurers = byInsurer(cases);
    expect(insurers.map((group) => group.name)).toEqual(["Cascade Fund", null]);
    expect(insurers[0].claim_numbers).toEqual(["C-1"]);
    expect(insurers[1].cases).toHaveLength(3);
  });
});

describe("the home screen by role", () => {
  const cases = [
    packet("new"),
    packet("sent", { route: "clinical_review", needs_review: 2 }),
    packet("ready", { route: "ready", unconfirmed: 0 }),
    packet("unread", { extracted: false }),
  ];

  it("follows what a person may do, not the role's name", () => {
    expect(homeKind({ permissions: ["view", "route"] })).toBe("adjuster");
    expect(homeKind({ permissions: ["view", "review"] })).toBe("clinical");
    expect(homeKind({ permissions: ["view", "access_log"] })).toBe("oversight");
  });

  it("puts the adjuster's undecided requests first", () => {
    const tiles = homeTiles("adjuster", cases);
    expect(tiles[0].mine).toBe(true);
    expect(tiles[0].cases.map((item) => item.case_id)).toEqual(["new"]);
    expect(tiles.find((tile) => tile.id === "ready")?.cases).toHaveLength(1);
  });

  it("puts what an adjuster sent first for the clinical reviewer", () => {
    const tiles = homeTiles("clinical", cases);
    expect(tiles[0].cases.map((item) => item.case_id)).toEqual(["sent"]);
    expect(tiles.find((tile) => tile.id === "finished")?.cases).toHaveLength(1);
  });

  it("shows the admin what is unread and still open", () => {
    const tiles = homeTiles("oversight", cases);
    expect(tiles.find((tile) => tile.id === "unread")?.cases).toHaveLength(1);
    expect(tiles[0].cases).toHaveLength(2);
  });

  it("opens on the first tile that has work in it", () => {
    const tiles = homeTiles("clinical", [packet("x", { needs_review: 1 })]);
    expect(firstTile(tiles).id).toBe("attention");
    expect(firstTile(homeTiles("clinical", [])).id).toBe("sent");
  });
});

describe("plain status lines", () => {
  it("says what a packet waits for", () => {
    expect(waitingOn(packet("a", { extracted: false }))).toBe("Not read yet");
    expect(waitingOn(packet("a", { needs_review: 1, rule_flags: 2 }))).toBe(
      "1 medication needs attention · 2 rule flags",
    );
    expect(waitingOn(packet("a", { unconfirmed: 0, route: "ready" }))).toBe("Finished, evidence ready");
  });

  it("counts a hand-off", () => {
    expect(sendLine({ ready: 0, held: 0, complete: false })).toBe("Nothing to send yet");
    expect(sendLine({ ready: 2, held: 4, complete: false })).toBe("2 of 6 medications ready · 4 held for review");
    expect(sendLine({ ready: 5, held: 0, complete: true })).toBe("All 5 medications ready to send");
  });
});

describe("the patient bar", () => {
  it("drops the practice-data suffix from a date of birth", () => {
    expect(plainWritten("1986-06-21 (fictional)")).toBe("1986-06-21");
    expect(plainWritten("1986-06-21")).toBe("1986-06-21");
  });

  it("counts medications no listed doctor ordered", () => {
    const doctors = [{ medication_ids: ["a", "b"] }, { medication_ids: ["c"] }];
    expect(unassigned(["a", "b", "c", "d"], doctors)).toBe(1);
    expect(unassigned(["a", "b"], doctors)).toBe(0);
  });
});

describe("workBars", () => {
  it("puts the packet with the most flagged values first and counts the rest as not decided", () => {
    const bars = workBars("clinical", [
      packet("a", { flagged_values: 1, unconfirmed: 9 }),
      packet("b", { flagged_values: 3, unconfirmed: 3 }),
      packet("c", { flagged_values: 0, unconfirmed: 0 }),
    ]);
    expect(bars.map((bar) => [bar.id, bar.flagged, bar.other, bar.total])).toEqual([
      ["b", 3, 0, 3],
      ["a", 1, 8, 9],
    ]);
  });
  it("counts rule flags for an adjuster", () => {
    const bars = workBars("adjuster", [packet("a", { rule_flags: 2, unconfirmed: 9 })]);
    expect(bars[0]).toMatchObject({ flagged: 2, other: 0, total: 2 });
  });
});

describe("the side panel of a packet", () => {
  const cases = [
    packet("a", { patient: moreno }),
    packet("b", { patient: { key: "lena chen", name: "Lena Chen", date_of_birth: null, record_number: null } }),
    packet("c", { patient: moreno }),
    packet("d"),
    packet("e"),
  ];

  it("lists every packet of the same patient and no other", () => {
    expect(patientPackets(cases, "a").map((item) => item.case_id)).toEqual(["a", "c"]);
    expect(patientPackets(cases, "b").map((item) => item.case_id)).toEqual(["b"]);
  });

  it("keeps a packet that names nobody on its own", () => {
    expect(patientPackets(cases, "d").map((item) => item.case_id)).toEqual(["d"]);
  });

  it("lists nothing for a packet that is not in the list", () => {
    expect(patientPackets(cases, "zzz")).toEqual([]);
    expect(patientPackets(cases, null)).toEqual([]);
  });
});
