import type { CaseSummary, Decision, FieldKey, Medication } from "../types";
import { FIELD_KEYS } from "../types";

// Values on this medication that no person has decided on yet.
export function pendingFields(medication: Medication): FieldKey[] {
  return FIELD_KEYS.filter((field) => medication[field].human_status === "pending");
}

// Values the checks flagged that are still waiting for a person.
export function flaggedFields(medication: Medication): FieldKey[] {
  return FIELD_KEYS.filter((field) => medication[field].review_required);
}

// One click confirms every value that is waiting and was not flagged. A
// flagged value always gets its own decision.
export function confirmable(medications: Medication[]): Decision[] {
  return medications.flatMap((medication) =>
    pendingFields(medication)
      .filter((field) => !medication[field].review_required)
      .map((field) => ({ medication_id: medication.id, field, action: "approve" as const })),
  );
}

export function undoable(medication: Medication): Decision[] {
  return FIELD_KEYS.filter((field) => medication[field].human_status !== "pending").map(
    (field) => ({ medication_id: medication.id, field, action: "undo" as const }),
  );
}

// Medications the checks flagged come first. validation_status does not
// change when a person decides, so a card stays where it is while you work.
export function attentionFirst(medications: Medication[]): Medication[] {
  const flagged = medications.filter((item) => item.validation_status === "needs_review");
  const clean = medications.filter((item) => item.validation_status !== "needs_review");
  return [...flagged, ...clean];
}

export type MedState = "attention" | "confirmed" | "clean";

export function medState(medication: Medication): MedState {
  if (medication.review_required) return "attention";
  if (pendingFields(medication).length === 0) return "confirmed";
  return "clean";
}

export function isFinished(item: CaseSummary): boolean {
  return item.extracted && item.unconfirmed === 0;
}

// Packets with a flagged value first, then ones with a rule flag, finished ones last.
export function worklist(cases: CaseSummary[]): CaseSummary[] {
  const rank = (item: CaseSummary) =>
    isFinished(item) ? 3 : item.needs_review > 0 ? 0 : item.rule_flags > 0 ? 1 : 2;
  return cases
    .map((item, index) => ({ item, index }))
    .sort((a, b) => rank(a.item) - rank(b.item) || a.index - b.index)
    .map((entry) => entry.item);
}

// The next unfinished packet after the current one, wrapping around.
export function nextCase(cases: CaseSummary[], currentId: string | null): CaseSummary | null {
  const start = cases.findIndex((item) => item.case_id === currentId);
  for (let step = 1; step <= cases.length; step += 1) {
    const item = cases[(start + step) % cases.length];
    if (item.case_id !== currentId && item.extracted && !isFinished(item)) return item;
  }
  return null;
}

function count(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`;
}

// The same two numbers everywhere: how many medications have a flagged value,
// and how many values that is. The packet list and the packet itself both say
// both, so "1" in one place and "2" in the other never look like a mistake.
export function attentionHeadline(
  medications: number,
  values: number,
): { title: string; values: string } {
  return {
    title: `${count(medications, "medication needs", "medications need")} attention`,
    values: `${count(values, "value", "values")} to check`,
  };
}

// The short form for the list of packets: "1 to review (2 values)".
export function attentionShort(medications: number, values: number | undefined): string {
  const inside = values ? ` (${count(values, "value", "values")})` : "";
  return `${medications} to review${inside}`;
}

// Values of an open medication that need nobody: read, not flagged and not
// yet decided. They fold into one line, so the value that does need a person
// is not one row among five that look the same.
export function quietFields(medication: Medication): FieldKey[] {
  return FIELD_KEYS.filter((field) => {
    const cell = medication[field];
    return (
      cell.human_status === "pending" &&
      !cell.review_required &&
      Boolean(cell.normalized || cell.raw)
    );
  });
}

// The pages a set of values was read from, lowest first, each with the first
// value found there. One page for the whole line is the usual case.
export function pagesOf(medication: Medication, fields: FieldKey[]): { page: number; field: FieldKey }[] {
  const seen = new Map<number, FieldKey>();
  for (const field of fields) {
    const page = medication[field].page;
    if (page && !seen.has(page)) seen.set(page, field);
  }
  return [...seen.entries()].sort((a, b) => a[0] - b[0]).map(([page, field]) => ({ page, field }));
}

// One short line for a packet in the side list: what it waits for. The
// medication and rule counts are on Home and on the packet itself.
export function listLine(item: CaseSummary): string {
  if (!item.extracted) return "Not processed yet";
  const route =
    item.route === "clinical_review"
      ? " · in clinical review"
      : item.route === "ready"
        ? " · evidence ready"
        : "";
  if (item.needs_review) return `${attentionShort(item.needs_review, item.flagged_values)}${route}`;
  if (isFinished(item)) return `✓ Finished${route}`;
  return `Ready to confirm${route}`;
}

// Flagged values of an open medication come first, so they sit right under
// its name. The rest keep their usual order.
export function flaggedFirst(medication: Medication): FieldKey[] {
  const flagged = FIELD_KEYS.filter((field) => medication[field].review_required);
  return [...flagged, ...FIELD_KEYS.filter((field) => !flagged.includes(field))];
}

function listWords(words: string[]): string {
  if (words.length <= 1) return words.join("");
  return `${words.slice(0, -1).join(", ")} and ${words[words.length - 1]}`;
}

// What the confirm button on one medication will confirm, in words. On a
// flagged medication it names the values, so nobody wonders whether it also
// confirms other medications or skips the flagged ones.
export function confirmLabel(
  medication: Medication,
  labels: Record<string, string>,
): { label: string; hint: string } {
  const fields = confirmable([medication]).map((item) => labels[item.field] || item.field);
  const named = listWords(fields.map((word) => word.toLowerCase()));
  const name = medication.medication_name.normalized || medication.medication_name.raw || "this medication";
  const flagged = flaggedFields(medication).length;
  if (flagged === 0) {
    return { label: "Confirm", hint: `Confirms the ${named} of ${name}. No other medication changes.` };
  }
  const left = `${count(flagged, "flagged value stays", "flagged values stay")} open`;
  return {
    // Always named: "the other 4 values" leaves the reader to work out which.
    label: `Confirm ${named}`,
    hint: `Confirms only the ${named} of ${name}. The ${left}, and no other medication changes.`,
  };
}

export type PacketStatus = "attention" | "ready" | "finished" | "unread";

// Where a packet stands, for the dot and the filter in the list of packets.
export function packetStatus(item: CaseSummary): PacketStatus {
  if (!item.extracted) return "unread";
  if (isFinished(item)) return "finished";
  return item.needs_review > 0 ? "attention" : "ready";
}

export const STATUS_WORDS: Record<PacketStatus, string> = {
  attention: "Needs attention",
  ready: "Ready to confirm",
  finished: "Finished",
  unread: "Not read yet",
};

// The packets that match the search box and the chosen filter. The search
// looks at the patient's name, the packet's title and the record number.
export function filterPackets(
  cases: CaseSummary[],
  query: string,
  status: PacketStatus | "all",
): CaseSummary[] {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  return cases.filter((item) => {
    if (status !== "all" && packetStatus(item) !== status) return false;
    const text = [item.patient?.name, item.title, item.patient?.record_number, item.case_id]
      .filter(Boolean)
      .join(" ")
      .toLowerCase();
    return words.every((word) => text.includes(word));
  });
}

// Page numbers to offer as buttons: all of them for a short packet, and for
// a long one the first, the last and the pages around the current one.
// A zero stands for a gap.
export function pageButtons(page: number, pageCount: number, limit = 9): number[] {
  if (pageCount <= limit) return Array.from({ length: pageCount }, (_, index) => index + 1);
  const keep = new Set([1, pageCount, page - 1, page, page + 1].filter((n) => n >= 1 && n <= pageCount));
  const sorted = [...keep].sort((a, b) => a - b);
  const out: number[] = [];
  sorted.forEach((n, index) => {
    if (index > 0 && n - sorted[index - 1] > 1) out.push(0);
    out.push(n);
  });
  return out;
}

// The medication to move to with J (step 1) or K (step -1), in the order the
// cards are listed. Stops at either end.
export function stepMedication(
  medications: Medication[],
  selectedId: string | null,
  step: 1 | -1,
): Medication | null {
  if (medications.length === 0) return null;
  const at = medications.findIndex((item) => item.id === selectedId);
  if (at === -1) return step === 1 ? medications[0] : medications[medications.length - 1];
  return medications[Math.min(medications.length - 1, Math.max(0, at + step))];
}

export const SHORTCUTS: { keys: string; does: string }[] = [
  { keys: "[  or  ←", does: "Previous page" },
  { keys: "]  or  →", does: "Next page" },
  { keys: "J", does: "Next medication" },
  { keys: "K", does: "Previous medication" },
  { keys: "?", does: "Show or hide this list" },
];
