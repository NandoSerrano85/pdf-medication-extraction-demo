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
