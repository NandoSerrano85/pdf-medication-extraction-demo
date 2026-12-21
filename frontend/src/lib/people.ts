import type { CaseSummary, User } from "../types";
import { isFinished } from "./review";

// The home screen groups the same packets three ways: by the patient they are
// about, by the doctors who wrote the orders, and by the insurer who decides
// the request. Everything here is counted from the list of packets.

export interface PatientGroup {
  key: string;
  // Null when the packet does not name a patient.
  name: string | null;
  date_of_birth: string | null;
  record_numbers: string[];
  doctors: { key: string; name: string }[];
  insurers: string[];
  cases: CaseSummary[];
  needs_review: number;
  open: number;
  // Packets whose patient name is unclear and nobody has chosen yet.
  names_to_check: number;
}

export interface DoctorGroup {
  key: string;
  name: string;
  patients: string[];
  cases: CaseSummary[];
  medication_count: number;
  needs_review: number;
}

export interface InsurerGroup {
  key: string;
  // Null when no packet in the group names an insurer.
  name: string | null;
  claim_numbers: string[];
  patients: string[];
  cases: CaseSummary[];
  ready: number;
  held: number;
}

function unique(values: (string | null | undefined)[]): string[] {
  return [...new Set(values.filter((value): value is string => Boolean(value)))];
}

// What to call the patient of one packet in a list.
export function patientLabel(item: CaseSummary): string {
  return item.patient.name || "Patient not named";
}

// Every packet of the same patient as this one, this one included. A packet
// that names nobody stands alone: two unnamed packets are not known to be
// about the same person.
export function patientPackets(cases: CaseSummary[], caseId: string | null): CaseSummary[] {
  const current = cases.find((item) => item.case_id === caseId);
  if (!current) return [];
  const key = current.patient.key;
  if (!key) return [current];
  return cases.filter((item) => item.patient.key === key);
}

// One group per patient. A packet that names nobody is its own group, because
// two unnamed packets are not known to be about the same person.
export function byPatient(cases: CaseSummary[]): PatientGroup[] {
  const groups = new Map<string, PatientGroup>();
  for (const item of cases) {
    const key = item.patient.key || `unnamed:${item.case_id}`;
    let group = groups.get(key);
    if (!group) {
      group = {
        key,
        name: item.patient.name,
        date_of_birth: null,
        record_numbers: [],
        doctors: [],
        insurers: [],
        cases: [],
        needs_review: 0,
        open: 0,
        names_to_check: 0,
      };
      groups.set(key, group);
    }
    group.cases.push(item);
    if (item.patient.check) group.names_to_check += 1;
    group.date_of_birth = group.date_of_birth || item.patient.date_of_birth;
    group.record_numbers = unique([...group.record_numbers, item.patient.record_number]);
    group.insurers = unique([...group.insurers, item.insurance.insurer]);
    for (const doctor of item.doctors) {
      if (!group.doctors.some((known) => known.key === doctor.key)) {
        group.doctors.push({ key: doctor.key, name: doctor.name });
      }
    }
    group.needs_review += item.needs_review;
    if (item.extracted && !isFinished(item)) group.open += 1;
  }
  return [...groups.values()].sort(
    (a, b) =>
      Number(b.needs_review > 0) - Number(a.needs_review > 0) ||
      Number(a.name === null) - Number(b.name === null) ||
      (a.name || "").localeCompare(b.name || ""),
  );
}

export function byDoctor(cases: CaseSummary[]): DoctorGroup[] {
  const groups = new Map<string, DoctorGroup>();
  for (const item of cases) {
    for (const doctor of item.doctors) {
      let group = groups.get(doctor.key);
      if (!group) {
        group = {
          key: doctor.key,
          name: doctor.name,
          patients: [],
          cases: [],
          medication_count: 0,
          needs_review: 0,
        };
        groups.set(doctor.key, group);
      }
      group.cases.push(item);
      group.patients = unique([...group.patients, item.patient.name]);
      group.medication_count += doctor.medication_count;
      group.needs_review += doctor.needs_review;
    }
  }
  return [...groups.values()].sort(
    (a, b) => b.cases.length - a.cases.length || a.name.localeCompare(b.name),
  );
}

// Named insurers first. Packets that name none are listed together, last, so
// it is plain which ones still need an insurer written down.
export function byInsurer(cases: CaseSummary[]): InsurerGroup[] {
  const groups = new Map<string, InsurerGroup>();
  for (const item of cases) {
    if (!item.extracted) continue;
    const name = item.insurance.insurer;
    const key = name ? name.toLowerCase() : "";
    let group = groups.get(key);
    if (!group) {
      group = { key, name, claim_numbers: [], patients: [], cases: [], ready: 0, held: 0 };
      groups.set(key, group);
    }
    group.cases.push(item);
    group.claim_numbers = unique([...group.claim_numbers, item.insurance.claim_number]);
    group.patients = unique([...group.patients, item.patient.name]);
    group.ready += item.insurance.ready;
    group.held += item.insurance.held;
  }
  return [...groups.values()].sort(
    (a, b) =>
      Number(a.name === null) - Number(b.name === null) ||
      (a.name || "").localeCompare(b.name || ""),
  );
}

export type HomeKind = "adjuster" | "clinical" | "oversight";

// Which home screen a person gets. It follows what they are allowed to do,
// not the name of the role, so a new role lands on the right one.
export function homeKind(user: Pick<User, "permissions">): HomeKind {
  if (user.permissions.includes("route")) return "adjuster";
  if (user.permissions.includes("review")) return "clinical";
  return "oversight";
}

export interface Tile {
  id: string;
  label: string;
  hint: string;
  cases: CaseSummary[];
  // The one that is this person's own work, shown first and filled in.
  mine?: boolean;
  warn?: boolean;
}

// The counts at the top of the home screen. The first tile is always the
// work that is waiting on this person.
export function homeTiles(kind: HomeKind, cases: CaseSummary[]): Tile[] {
  const read = cases.filter((item) => item.extracted);
  if (kind === "adjuster") {
    return [
      {
        id: "decide",
        label: "Your decision",
        hint: "Not yet sent to clinical review or marked ready",
        cases: read.filter((item) => item.route === "new"),
        mine: true,
      },
      {
        id: "flags",
        label: "Rule flags",
        hint: "A medication rule found something to look at",
        cases: read.filter((item) => item.rule_flags > 0 && item.route !== "ready"),
        warn: true,
      },
      {
        id: "clinical",
        label: "Clinical review",
        hint: "You sent these on, waiting for the reviewer",
        cases: read.filter((item) => item.route === "clinical_review"),
      },
      {
        id: "ready",
        label: "Evidence ready",
        hint: "Marked ready for the insurer",
        cases: read.filter((item) => item.route === "ready"),
      },
    ];
  }
  if (kind === "clinical") {
    return [
      {
        id: "sent",
        label: "Sent to you",
        hint: "Asked for a clinical review",
        cases: read.filter((item) => item.route === "clinical_review" && !isFinished(item)),
        mine: true,
      },
      {
        id: "attention",
        label: "Need attention",
        hint: "The checks flagged something a person must decide",
        cases: read.filter((item) => item.needs_review > 0),
        warn: true,
      },
      {
        id: "confirm",
        label: "Ready to confirm",
        hint: "Nothing flagged, waiting for a confirm",
        cases: read.filter((item) => item.needs_review === 0 && !isFinished(item)),
      },
      {
        id: "finished",
        label: "Finished",
        hint: "Every value has been decided",
        cases: read.filter(isFinished),
      },
    ];
  }
  return [
    {
      id: "open",
      label: "In progress",
      hint: "Read, with values not yet decided",
      cases: read.filter((item) => !isFinished(item)),
      mine: true,
    },
    {
      id: "attention",
      label: "Need attention",
      hint: "The checks flagged something a person must decide",
      cases: read.filter((item) => item.needs_review > 0),
      warn: true,
    },
    {
      id: "unread",
      label: "Not read",
      hint: "Added but not processed",
      cases: cases.filter((item) => !item.extracted),
    },
    {
      id: "finished",
      label: "Finished",
      hint: "Every value has been decided",
      cases: read.filter(isFinished),
    },
  ];
}

// The first tile that has anything in it, so the list under the tiles opens
// on work, not on an empty "nothing waiting".
export function firstTile(tiles: Tile[]): Tile {
  return tiles.find((tile) => tile.cases.length > 0) || tiles[0];
}

// One line on what a packet is waiting for, for whoever is reading the list.
export function waitingOn(item: CaseSummary): string {
  if (!item.extracted) return "Not read yet";
  if (isFinished(item)) {
    return item.route === "ready" ? "Finished, evidence ready" : "Finished";
  }
  const parts: string[] = [];
  if (item.needs_review > 0) {
    parts.push(`${item.needs_review} ${item.needs_review === 1 ? "medication needs" : "medications need"} attention`);
  } else {
    parts.push("Ready to confirm");
  }
  if (item.rule_flags > 0) {
    parts.push(`${item.rule_flags} rule ${item.rule_flags === 1 ? "flag" : "flags"}`);
  }
  if (item.route === "clinical_review") parts.push("in clinical review");
  if (item.route === "ready") parts.push("evidence ready");
  return parts.join(" · ");
}

// "2 of 6 ready" for a hand-off, or why there is nothing to count.
export function sendLine(progress: { ready: number; held: number; complete: boolean }): string {
  const total = progress.ready + progress.held;
  if (total === 0) return "Nothing to send yet";
  const meds = total === 1 ? "medication" : "medications";
  if (progress.complete) return `All ${total} ${meds} ready to send`;
  return `${progress.ready} of ${total} ${meds} ready · ${progress.held} held for review`;
}

// A date of birth or an insurer as written, without the "(fictional)" the
// practice packets print after it. The notice at the top of the screen already
// says so. Only the words on screen change: the stored value still matches the page.
export function plainWritten(value: string): string {
  return value.replace(/\s*\(fictional\)\s*$/i, "");
}

// Medications on the packet that no listed doctor ordered, for example one
// the patient reported. It explains "3 orders" beside "4 medications".
export function unassigned(medicationIds: string[], doctors: { medication_ids: string[] }[]): number {
  const ordered = new Set(doctors.flatMap((doctor) => doctor.medication_ids));
  return medicationIds.filter((id) => !ordered.has(id)).length;
}

// One bar on the Home chart: how much of a packet still waits for a person.
export interface WorkBar {
  id: string;
  name: string;
  // Flagged values (or rule flags for an adjuster), the part marked as needing attention.
  flagged: number;
  // Values nobody has decided on that no check flagged.
  other: number;
  total: number;
}

// The packets with the most waiting first. An adjuster counts rule flags,
// everyone else counts values, so the unit matches the tiles beside it.
export function workBars(kind: HomeKind, cases: CaseSummary[], limit = 7): WorkBar[] {
  return cases
    .filter((item) => item.extracted)
    .map((item) => {
      const flagged = kind === "adjuster" ? item.rule_flags : (item.flagged_values ?? item.needs_review);
      const other = kind === "adjuster" ? 0 : Math.max(0, item.unconfirmed - flagged);
      return { id: item.case_id, name: patientLabel(item), flagged, other, total: flagged + other };
    })
    .filter((bar) => bar.total > 0)
    .sort((a, b) => b.flagged - a.flagged || b.total - a.total || a.name.localeCompare(b.name))
    .slice(0, limit);
}
