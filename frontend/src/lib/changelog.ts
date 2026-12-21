import type { AuditEvent, Medication, SignatureCounts } from "../types";
import { FIELD_LABELS, fieldText } from "./format";

const ROLES: Record<string, string> = {
  clinician: "Clinical reviewer",
  adjuster: "Adjuster",
  admin: "Admin",
  doctor: "Doctor",
};

export function roleLabel(role: string | null | undefined): string {
  if (!role) return "";
  return ROLES[role] || role[0].toUpperCase() + role.slice(1);
}

// "Noor Nurse, Clinical reviewer". Older entries only have the account name.
export function signerLine(event: AuditEvent): string {
  const name = event.signer_name || event.reviewer;
  const role = roleLabel(event.signer_role);
  return role ? `${name}, ${role}` : name;
}

const SEND_TO: Record<string, string> = {
  records: "the records system",
  pharmacy: "the pharmacy",
  insurance: "the insurance",
};

const VERBS: Record<string, string> = {
  approve: "Confirmed",
  edit: "Changed",
  reject: "Marked wrong",
  undo: "Undone",
  confirm_prescription: "Order confirmed",
  dispute_prescription: "Order disputed",
  reopen_prescription: "Answer taken back",
};

// "Confirmed", "Changed", for the one line under a value.
export function actionWord(event: AuditEvent): string {
  return VERBS[event.action] || event.action;
}

// A doctor's call (sign-off, a cleared warning, an answer on an order), or
// null for any other entry.
export function doctorLine(event: AuditEvent): string | null {
  const reason = event.note ? `: ${event.note}` : "";
  switch (event.action) {
    case "sign_off":
      return `Signed off the medication list (${event.new_value || "no count"})${reason}`;
    case "withdraw_sign_off":
      return "Withdrew the sign-off";
    case "clear_warning":
      return `Cleared a warning (${event.new_value || "no wording"})${reason}`;
    case "restore_warning":
      return `Put a cleared warning back (${event.new_value || "no wording"})`;
    case "confirm_prescription":
      return `Confirmed writing the order for ${event.new_value || "a medication"}`;
    case "dispute_prescription":
      return `Disputed the order for ${event.new_value || "a medication"}${reason}`;
    case "reopen_prescription":
      return `Took back their answer on the order for ${event.new_value || "a medication"}`;
    default:
      return null;
  }
}

// An order written in the app or a prior authorization request, or null for
// any other entry.
export function orderLine(event: AuditEvent): string | null {
  const reason = event.note ? `: ${event.note}` : "";
  switch (event.action) {
    case "add_order":
      return `Wrote a new order (${event.new_value || "no wording"})${event.note ? `. ${event.note}` : ""}`;
    case "cancel_order":
      return `Removed an order written in the app (${event.old_value || "no wording"})${reason}`;
    case "prepare_prior_auth":
      return `Prepared a prior authorization request for ${event.new_value || "a medication"}${reason}`;
    case "withdraw_prior_auth":
      return `Took back the prior authorization request for ${event.new_value || "a medication"}`;
    default:
      return null;
  }
}

// A choice of the patient's name, or null for any other entry.
export function patientLine(event: AuditEvent): string | null {
  const quote = (value: string | null) => (value ? `“${value}”` : "no name");
  switch (event.action) {
    case "confirm_patient":
      return `Confirmed the patient's name, ${quote(event.new_value)}`;
    case "correct_patient":
      return `Changed the patient's name from ${quote(event.old_value)} to ${quote(event.new_value)}`;
    case "undo_patient":
      return `Took back the choice of the patient's name, ${quote(event.old_value)}. It is ${quote(event.new_value)} again, as read`;
    // A change to which patient record a packet is in. The server wrote
    // the sentence, so every packet the change touched reads the same.
    case "merge_patient":
    case "split_patient":
    case "place_patient":
    case "apart_patient":
    case "undo_patient_link":
      return event.new_value || "Changed the patient record";
    default:
      return null;
  }
}

// What was done, without who or when: "Changed the dose of Lisinopril from “10 mg” to “20 mg”".
export function describeEvent(event: AuditEvent, medications: Medication[]): string {
  if (event.action === "reset") return "Started the review over";
  if (event.action === "route") return `Routed the packet (${event.new_value || "no status"})`;
  if (event.action === "confirm_check") {
    return `Checked against the page: ${event.new_value || "a check"}`;
  }
  if (event.action === "reopen_check") return `Reopened a check: ${event.new_value || "a check"}`;
  if (event.action === "send" || event.action === "send_failed") {
    const to = SEND_TO[(event.check_key || "").split(":")[1]] || "another system";
    const what = event.new_value || "the medication list";
    return event.action === "send"
      ? `Sent ${what} (${to}). ${event.note || ""}`.trim()
      : `Tried to send ${what} (${to}). It was not sent. ${event.note || ""}`.trim();
  }
  const patient = patientLine(event);
  if (patient) return patient;
  const doctor = doctorLine(event);
  if (doctor) return doctor;
  const order = orderLine(event);
  if (order) return order;
  const medication = medications.find((item) => item.id === event.medication_id);
  const name =
    medication?.medication_name.normalized || medication?.medication_name.raw || "a medication";
  const label = (event.field && FIELD_LABELS[event.field]) || "value";
  const target =
    event.field === "medication_name" ? `the name of ${name}` : `the ${label.toLowerCase()} of ${name}`;
  const show = (value: string | null) =>
    value ? `“${fieldText(event.field || "", value, null)}”` : "empty";
  if (event.action === "edit") {
    return `Changed ${target} from ${show(event.old_value)} to ${show(event.new_value)}`;
  }
  if (event.action === "approve") {
    return event.old_value
      ? `Confirmed ${target} (${show(event.old_value)})`
      : `Confirmed ${target} is not in the document`;
  }
  if (event.action === "reject") return `Marked ${target} wrong (${show(event.old_value)})`;
  if (event.action === "undo") return `Undid the decision on ${target}`;
  return `${event.action} ${target}`;
}

// The entries for one value, oldest first.
export function valueEntries(audit: AuditEvent[], medicationId: string, field: string): AuditEvent[] {
  return audit.filter((event) => event.medication_id === medicationId && event.field === field);
}

// The decision that stands on a value now: the newest entry for it, unless it
// was undone or the review was started over since.
export function standingEntry(
  audit: AuditEvent[],
  medicationId: string,
  field: string,
): AuditEvent | null {
  for (let index = audit.length - 1; index >= 0; index -= 1) {
    const event = audit[index];
    if (event.action === "reset") return null;
    if (event.medication_id === medicationId && event.field === field) {
      return event.action === "undo" ? null : event;
    }
  }
  return null;
}

export type SignatureMark = "ok" | "bad" | "none";

// How one entry's signature stands, as a mark and the words beside it.
export function signatureMark(event: AuditEvent): { mark: SignatureMark; text: string } {
  const status = event.signature_status;
  if (status === "valid") return { mark: "ok", text: `Signed ${event.signature_code}` };
  if (!status || status === "unsigned") return { mark: "none", text: "Not signed" };
  return { mark: "bad", text: event.signature_note || "Signature does not check out" };
}

// One sentence for the top of the log.
export function signatureSummary(counts: SignatureCounts | undefined): string {
  if (!counts || counts.entries === 0) return "Nothing yet.";
  const entries = counts.entries === 1 ? "1 entry" : `${counts.entries} entries`;
  if (counts.problems > 0) {
    const bad = counts.problems === 1 ? "1 signature does" : `${counts.problems} signatures do`;
    return `${entries}. ${bad} not check out: the log was altered after it was written.`;
  }
  if (counts.unchecked > 0) {
    return `${entries}. ${counts.unchecked} signed with a different key, so not checked here.`;
  }
  if (counts.unsigned > 0) {
    return `${entries}. ${counts.valid} signed and checked, ${counts.unsigned} from before signatures were added.`;
  }
  return counts.entries === 1
    ? "1 entry. Its signature checks out."
    : `${entries}. Every signature checks out.`;
}
