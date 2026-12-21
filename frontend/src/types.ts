export type FieldKey =
  | "medication_name"
  | "dose"
  | "frequency"
  | "start_date"
  | "prescriber";

export interface FieldValue {
  raw: string | null;
  normalized: string | null;
  page: number | null;
  source_text: string | null;
  validation_status: "accepted" | "needs_review";
  review_required: boolean;
  reasons: string[];
  human_status: "pending" | "approved" | "rejected" | "edited";
}

export interface Medication {
  id: string;
  medication_name: FieldValue;
  dose: FieldValue;
  frequency: FieldValue;
  start_date: FieldValue;
  prescriber: FieldValue;
  source_text: string;
  source_page: number | null;
  validation_status: "accepted" | "needs_review";
  review_required: boolean;
}

export interface Usage {
  provider: string;
  model: string;
  priced_model: string;
  input_tokens: number;
  output_tokens: number;
  token_source: string;
  estimated_cost_usd: number;
  hypothetical: boolean;
  pricing_note: string;
}

export interface Extraction {
  case_id: string;
  synthetic: true;
  disclaimer: string;
  mode: string;
  model: string;
  page_count: number;
  pages: { page: number; kind: "text" | "ocr" | "handwriting" | "voice"; char_count: number; text: string }[];
  medications: Medication[];
  usage: Usage;
  warnings: string[];
}

export interface AuditEvent {
  id: string;
  ts: string;
  reviewer: string;
  case_id: string;
  medication_id: string | null;
  field: string | null;
  action: string;
  old_value: string | null;
  new_value: string | null;
  // Which check, warning, order or sent message the entry is about.
  check_key?: string | null;
  // The reason a doctor gave for clearing a warning or disputing an order.
  note?: string | null;
  // Who signed the entry. Entries from before signatures have none.
  signer_name?: string | null;
  signer_role?: string | null;
  signature?: string | null;
  signature_code?: string | null;
  signature_status?: "valid" | "unsigned" | "altered" | "other_key" | "broken_chain";
  signature_note?: string;
}

// How the signatures on a case's whole change log stand.
export interface SignatureCounts {
  entries: number;
  signed: number;
  unsigned: number;
  valid: number;
  unchecked: number;
  problems: number;
  ok: boolean;
}

// A doctor's final approval of the medication list.
export interface SignOff {
  signed: boolean;
  // Signed, then a value changed, so the list as it stands is not signed.
  stale: boolean;
  changes_since: number;
  by: string | null;
  name: string | null;
  at: string | null;
  note: string | null;
  // Values still waiting for a reviewer. Sign-off is refused until zero.
  waiting: number;
  // Values no reviewer has confirmed. Not flagged, so they do not block.
  unconfirmed: number;
  medications: number;
  // History and opioid warnings no doctor has cleared.
  open_warnings: number;
  can_sign: boolean;
}

// The named prescriber's answer on one medication.
export interface PrescriptionAnswer {
  medication_id: string;
  key: string;
  // True when the order names the signed-in doctor.
  mine: boolean;
  match: "full" | "family" | null;
  standing: "open" | "confirmed" | "disputed";
  by: string | null;
  name: string | null;
  at: string | null;
  note: string | null;
}

// One line of a doctor's own list, across every packet.
export interface MyPrescription extends PrescriptionAnswer {
  case_id: string;
  case_title: string;
  medication_name: string;
  dose: string | null;
  frequency: string | null;
  start_date: string | null;
  prescriber: string;
  page: number | null;
  unreviewed: boolean;
}

export interface MyPrescriptions {
  names: string[];
  open: number;
  prescriptions: MyPrescription[];
}

export interface Evidence {
  medication_id: string | null;
  medication_name: string;
  page: number | null;
  source_text: string;
}

export interface Finding {
  id: string;
  rule_id: string;
  rule_title: string;
  severity: "high" | "medium" | "low";
  status: "flag" | "met";
  message: string;
  evidence: Evidence[];
  unreviewed: boolean;
}

export interface RuleFindings {
  case_id: string;
  note: string;
  medications_checked: number;
  flag_count: number;
  rules: { id: string; type: string; title: string; text: string; severity: string }[];
  findings: Finding[];
}

// What was found about the pages themselves, before any medication is read.
export interface PacketCheck {
  note: string;
  page_count: number;
  unique_pages: number;
  patient: string | null;
  copies: { page: number; copy_of: number; exact: boolean; added: string[] }[];
  copy_groups: { page: number; copies: number[] }[];
  near: { page: number; like: number; differs: string[]; check?: SettledMark }[];
  other_patient: {
    page: number;
    name: string | null;
    record_number: string | null;
    reason: string;
    check?: SettledMark;
  }[];
  missing: {
    kind: "record" | "pages";
    page: number;
    source_text: string;
    reason: string;
    check?: SettledMark;
  }[];
  // How many findings still need a person. Copies do not: they are simply
  // read once. A finding a reviewer has checked no longer counts.
  attention: number;
  settled_checks?: number;
}

// Whether a person has checked one finding against the page, and who.
export interface SettledMark {
  key: string;
  settled: boolean;
  settled_by: string | null;
  settled_at: string | null;
  // A doctor cleared it as a warning, with a reason. That also settles it.
  cleared?: boolean;
  cleared_by?: string | null;
  cleared_reason?: string | null;
}

export interface OpioidCheck extends SettledMark {
  part: "total" | "uncounted" | "sedative" | "duration";
  medication_id: string | null;
  text: string;
  page: number | null;
}

// The guard's second look at one name read from handwriting or a voice note.
export interface NameCheck {
  medication_id: string;
  page: number | null;
  source: string;
  // A person has already confirmed or typed the name.
  settled: boolean;
  read: string;
  on_list: boolean;
  dose: string | null;
  dose_fit: "fits" | "outside" | "unknown";
  level: "ok" | "look" | "warn";
  message: string;
  candidates: { name: string; likeness: number; dose: "fits" | "outside" | "unknown" }[];
}

export interface NameGuard {
  note: string;
  checks: NameCheck[];
  attention: number;
}

// One opioid order as morphine equivalents a day, with the sum that gave it.
export interface OpioidLine {
  medication_id: string;
  medication_name: string;
  page: number;
  source_text: string;
  dose: string | null;
  frequency: string | null;
  unreviewed: boolean;
  other_doses_on_file: boolean;
  mme: number;
  per_day: number | null;
  factor: number;
  as_needed: boolean;
  working: string;
}

// The opioid and sedative section for one case.
export interface OpioidView {
  note: string;
  // False when the case has no opioid at all. The section is then hidden.
  applies: boolean;
  caution_at: number;
  high_above: number;
  total_mme: number;
  level: "below" | "caution" | "high";
  as_needed_counted: boolean;
  lines: OpioidLine[];
  uncounted: {
    medication_id: string;
    medication_name: string;
    page: number;
    source_text: string;
    dose: string | null;
    frequency: string | null;
    reason: string;
  }[];
  sedatives: {
    medication_id: string;
    medication_name: string;
    page: number;
    source_text: string;
    dose: string | null;
    frequency: string | null;
    kind: string;
    unreviewed: boolean;
  }[];
  overlap: boolean;
  duration: {
    first_date: string;
    first_page: number;
    last_date: string;
    still_taking: boolean;
    days: number;
    threshold: number;
    over: boolean;
  } | null;
  over_time: { date: string; total_mme: number; pages: number[] }[];
  peak: { date: string; total_mme: number; pages: number[] } | null;
  // The findings a person can settle, and how many are still open.
  checks?: OpioidCheck[];
  attention?: number;
  settled_checks?: number;
}

// One thing that happened to a drug, with the page it was read from.
export interface HistoryEvent {
  kind:
    | "started"
    | "listed"
    | "raised"
    | "lowered"
    | "changed"
    | "stopped"
    | "held"
    | "restarted"
    | "differs"
    | "mentioned";
  label: string;
  date: string | null;
  date_basis: "stated" | "page" | "none";
  dose: string | null;
  frequency: string | null;
  earlier_dose: string | null;
  earlier_frequency: string | null;
  prescriber: string | null;
  page: number;
  source_text: string;
  // "stated": the page says so. "worked_out": inferred from two pages.
  basis: "stated" | "worked_out";
  // The word the page itself used, such as "held" or "discontinued".
  wording: string | null;
  draft: boolean;
  note: string | null;
  check: string[];
  also: { page: number; date: string | null; source_text: string }[];
}

// One thing to check on a drug's history, and who settled it if anyone has.
export interface HistoryCheck extends SettledMark {
  text: string;
  page: number | null;
}

export interface DrugHistory {
  name: string;
  status: "active" | "stopped" | "on_hold" | "mentioned";
  current: { dose: string | null; frequency: string | null } | null;
  changes: number;
  needs_check: boolean;
  conflicts: string[];
  medication_ids: string[];
  events: HistoryEvent[];
  checks: HistoryCheck[];
}

export interface MedicationHistory {
  case_id: string;
  note: string;
  drug_count: number;
  change_count: number;
  check_count: number;
  open_checks: number;
  settled_checks: number;
  drugs: DrugHistory[];
}

export interface Fact {
  label: string;
  value: string;
  // Null for a patient name a person typed that is not written in the packet.
  page: number | null;
  source_text: string;
}

export interface HandoffItem {
  medication_id: string;
  values: Partial<Record<FieldKey, string | null>>;
  page: number | null;
}

export interface HandoffHeld {
  medication_id: string;
  medication_name: string;
  reasons: string[];
  page: number | null;
}

// What goes to one recipient (the insurance or the pharmacy) for a case.
export interface HandoffPacket {
  id: "insurance" | "pharmacy";
  label: string;
  purpose: string;
  fields: { key: FieldKey; label: string }[];
  cites_page: boolean;
  left_out: string[];
  facts: Fact[];
  missing_facts: string[];
  ready: HandoffItem[];
  held: HandoffHeld[];
  removed: string[];
  flags: {
    id: string;
    rule_id: string;
    rule_title: string;
    severity: "high" | "medium" | "low";
    message: string;
    unreviewed: boolean;
  }[];
  complete: boolean;
}

export interface Handoff {
  case_id: string;
  note: string;
  recipients: HandoffPacket[];
}

// One message in a case's send log. Tried again, it is still one row.
export interface SendRow {
  id: string;
  recipient: "records" | "pharmacy" | "insurance";
  label: string;
  tries: number;
  status: "sent" | "failed";
  // "3 medications to records.example.org"
  what: string;
  detail: string;
  fingerprint: string;
  at: string;
  by: string;
  role: string | null;
}

// Where sending to one recipient stands.
export interface OutboundDestination {
  id: "records" | "pharmacy" | "insurance";
  label: string;
  // An address is set in the server's settings.
  on: boolean;
  host: string | null;
  format: string;
  ready: number;
  held: number;
  // Prepared prior authorization requests that go with the list (insurance).
  requests: number;
  can_send: boolean;
  why_not: string | null;
  last: SendRow | null;
  // The other side already has the list as it stands now.
  up_to_date: boolean;
}

export interface Outbound {
  on: boolean;
  destinations: OutboundDestination[];
  sends: SendRow[];
}

export interface Route {
  status: "new" | "clinical_review" | "ready";
  label: string;
  note: string;
  by: string | null;
  ts: string | null;
}

export interface User {
  username: string;
  name: string;
  role: "adjuster" | "clinician" | "doctor" | "admin";
  permissions: string[];
  // False for a person who sees only the patients assigned to them.
  sees_all?: boolean;
}

export interface AccessEntry {
  ts: string;
  user: string | null;
  role: string | null;
  action: string;
  case_id: string | null;
  page: number | null;
  detail: string | null;
  // The network address a sign-in came from.
  addr?: string | null;
}

export interface CaseSummary {
  case_id: string;
  title: string;
  summary: string;
  extracted: boolean;
  medication_count: number;
  needs_review: number;
  // Flagged values inside those medications. Absent on an older server.
  flagged_values?: number;
  // Values no person has decided on yet. Zero means the packet is finished.
  unconfirmed: number;
  rule_flags: number;
  set: "core" | "messy" | "holdout" | "inbox" | "history" | "packet";
  route: Route["status"];
  mode: string | null;
  estimated_cost_usd: number | null;
  hypothetical: boolean | null;
  patient: PatientSummary;
  doctors: DoctorSummary[];
  insurance: InsuranceSummary;
  pharmacy: SendProgress;
}

// How much of a hand-off is ready: medications that can go, and ones held back.
export interface SendProgress {
  ready: number;
  held: number;
  complete: boolean;
}

// Who a packet connects, as written on the packet. A null was not written.
export interface PatientSummary {
  key: string | null;
  name: string | null;
  date_of_birth: string | null;
  record_number: string | null;
  // The name is unclear and nobody has chosen yet. Absent on an older server.
  check?: boolean;
  // A person confirmed or corrected the name.
  decided?: boolean;
  // The name the software read, whatever a person chose since.
  read?: string | null;
}

// One name a reviewer can pick for the patient.
export interface PatientNameOption {
  value: string;
  // How the name is known: "As heard in the recording", "On 2 other packets".
  note: string;
  source: "read" | "on_file" | "packet";
  page?: number;
  source_text?: string;
}

// The patient's name for one packet and how it stands.
export interface PatientNameView {
  status: "clear" | "check" | "missing" | "decided";
  name: string | null;
  read: (Cited & { how: string; kind: string; pages: number }) | null;
  reasons: string[];
  options: PatientNameOption[];
  decision: {
    name: string;
    read: string | null;
    action: "confirmed" | "corrected";
    by: string;
    by_name: string | null;
    at: string;
  } | null;
  // Other packets where the same name was read and nobody has chosen yet.
  read_the_same: { case_id: string; title: string }[];
}

export interface DoctorSummary {
  key: string;
  name: string;
  // The provider who made the request, not only a prescriber on an order.
  requesting: boolean;
  medication_count: number;
  needs_review: number;
}

export interface InsuranceSummary extends SendProgress {
  insurer: string | null;
  claim_number: string | null;
}

// A written fact with the page and line it was read from.
export interface Cited {
  value: string;
  // Null for a name a person typed that is not written in the packet.
  page: number | null;
  source_text: string;
  // Read from a recording, so the spelling is as it was heard.
  spoken?: boolean;
}

// Another patient record that may be the same person, or one found by search.
export interface PatientRecordRow {
  id: string;
  name: string | null;
  date_of_birth: string | null;
  record_numbers: string[];
  packets: number;
  // Why it is offered. Absent on a search result.
  why?: string;
}

// A merge, a move or an answer that still stands and can be undone.
export interface PatientRecordChange {
  id: string;
  kind: "merge" | "split" | "place" | "apart";
  text: string;
  by: string;
  by_name: string | null;
  at: string;
  packets: number;
}

// The patient record a packet is in. One record per patient, across packets.
export interface PatientRecordView {
  // Null when the packet names nobody and no person has placed it.
  id: string | null;
  name: string | null;
  date_of_birth: string | null;
  record_numbers: string[];
  packets: number;
  // A person put this packet in this record.
  placed: boolean;
  can_change: boolean;
  suggestions: PatientRecordRow[];
  changes: PatientRecordChange[];
}

export interface People {
  patient: {
    // The id of the patient record, which packets are grouped by.
    key: string | null;
    name: Cited | null;
    date_of_birth: Cited | null;
    record_number: Cited | null;
  };
  doctors: {
    key: string;
    name: string;
    requesting: boolean;
    page: number | null;
    source_text: string | null;
    medication_ids: string[];
    needs_review: number;
  }[];
  insurance: SendProgress & { insurer: Cited | null; claim_number: Cited | null };
  pharmacy: SendProgress;
}

export interface CaseDetail {
  title: string;
  summary: string;
  review_stale: boolean;
  audit: AuditEvent[];
  sign_off: SignOff;
  prescriptions: PrescriptionAnswer[];
  signatures?: SignatureCounts;
  packet: PacketCheck;
  findings: RuleFindings;
  history: MedicationHistory;
  opioids: OpioidView;
  name_guard: NameGuard;
  // Absent on a server that does not read them yet.
  order_details?: OrderDetails;
  // Orders a doctor wrote in the app, and prior authorization requests.
  // Absent on a server that does not have them yet.
  orders?: WrittenOrders;
  prior_auth?: PriorAuthView;
  facts: Fact[];
  handoff: Handoff;
  // Absent on a server that cannot send outward yet.
  outbound?: Outbound;
  people: People;
  patient_name: PatientNameView;
  // Absent on a server from before the patient index.
  patient_record?: PatientRecordView;
  route: Route;
  // Whether a model service is set up to answer questions about a packet.
  // Absent on a server from before it.
  assistant?: {
    enabled: boolean;
    model: string | null;
    lookup_by_meaning?: boolean;
    // What the library of published sources holds. Null or absent: none.
    published?: { documents: number; labels: number; papers?: number; drugs: number } | null;
  };
  extraction: Extraction;
}

// One passage of the packet that was looked up for a question.
export interface AskSource {
  number: number;
  page: number | null;
  text: string;
  // The line to show on the page. Null for a row of the medication list.
  line: string | null;
  kind: "page" | "list" | "whole_list" | "published";
  medication_id: string | null;
  // Whether the answer names this passage.
  used: boolean;
  // Only on a passage of a published source: what it is from, its date,
  // and where the same text can be read at the publisher.
  title?: string;
  // "label" for a drug label, "study" or "guideline" for a paper.
  document_kind?: string;
  heading?: string;
  publisher?: string;
  dated?: string;
  url?: string;
  license?: string;
}

// Which a question is asked of: this packet's pages, or published sources.
export type AskScope = "packet" | "published";

export interface AskAnswer {
  // Absent from an older server, which only answers from the packet.
  scope?: AskScope;
  answer: string;
  found: boolean;
  // False when no passage matched, so the model was not asked.
  asked_model: boolean;
  sources: AskSource[];
  notes: string[];
  // How the passages were found: by their words, or by words and meaning.
  lookup?: "words" | "words and meaning";
  model: string;
  seconds: number;
  tokens: { question: number | null; answer: number | null } | null;
}

export interface Rect {
  x: number;
  y: number;
  w: number;
  h: number;
}

export const FIELD_KEYS: FieldKey[] = [
  "medication_name",
  "dose",
  "frequency",
  "start_date",
  "prescriber",
];

export type DecisionAction = "edit" | "approve" | "reject" | "undo";

export interface Decision {
  medication_id: string;
  field: FieldKey;
  action: DecisionAction;
  value?: string;
}

// The rest of an order, read from its line by pattern. Not reviewed values.
export interface OrderDetail {
  route: string | null;
  form: string | null;
  quantity: string | null;
  refills: string | null;
  days_supply: string | null;
  ndc: string | null;
  page: number | null;
  source_text: string;
  // Which of these came from the line under the order, and that line.
  from_line_below: string[];
  line_below: string | null;
}

export interface OrderDetails {
  note: string;
  items: Record<string, OrderDetail>;
}

// Marks a medication a doctor typed in the app, not one read from a page.
export interface WrittenOrder {
  medication_id: string;
  by: string;
  by_name: string | null;
  at: string;
}

export interface WrittenOrders {
  note: string;
  items: WrittenOrder[];
}

// What a doctor types to write a new order.
export interface OrderDraft {
  medication_name: string;
  dose: string;
  frequency: string;
  start_date: string;
}

// Shown before an order is saved. The doctor writes it anyway or goes back.
export interface OrderWarning {
  kind: "name" | "same_drug" | "rule";
  title: string;
  message: string;
}

// The server's answer to a new order: saved, or the warnings to read first.
export type OrderAnswer =
  | (CaseDetail & { saved: true; warnings: OrderWarning[]; medication_id: string })
  | { saved: false; warnings: OrderWarning[] };

export type Urgency = "standard" | "urgent";

// What a nurse or doctor types for a prior authorization request.
export interface PriorAuthDraft {
  urgency: Urgency;
  reason: string;
  tried: string;
  diagnosis: string;
  quantity: string;
}

export interface PriorAuthDocument {
  title: string;
  packet: string;
  medication_id: string;
  medication_name: string;
  notice: string;
  sections: { heading: string; lines: { label: string; value: string }[] }[];
}

export interface PriorAuthItem {
  medication_id: string;
  medication_name: string;
  // out_of_date: the order changed after the request was prepared.
  status: "none" | "prepared" | "out_of_date";
  // Why a request cannot be prepared yet. Empty when it can.
  held: string[];
  start: PriorAuthDraft;
  request: { by: string; name: string; role: string | null; at: string; urgency: Urgency } | null;
  // Present only for a current request.
  document?: PriorAuthDocument;
  text?: string;
}

export interface PriorAuthView {
  case_id: string;
  note: string;
  // Header facts the packet does not give, in plain words.
  missing: string[];
  prepared: number;
  items: PriorAuthItem[];
}
