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
  pages: { page: number; kind: "text" | "ocr"; char_count: number; text: string }[];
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

export interface Fact {
  label: string;
  value: string;
  page: number;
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
  role: "adjuster" | "clinician" | "admin";
  permissions: string[];
}

export interface AccessEntry {
  ts: string;
  user: string | null;
  role: string | null;
  action: string;
  case_id: string | null;
  page: number | null;
  detail: string | null;
}

export interface CaseSummary {
  case_id: string;
  title: string;
  summary: string;
  extracted: boolean;
  medication_count: number;
  needs_review: number;
  // Values no person has decided on yet. Zero means the packet is finished.
  unconfirmed: number;
  rule_flags: number;
  set: "core" | "messy" | "holdout" | "inbox";
  route: Route["status"];
  mode: string | null;
  estimated_cost_usd: number | null;
  hypothetical: boolean | null;
}

export interface CaseDetail {
  title: string;
  summary: string;
  review_stale: boolean;
  audit: AuditEvent[];
  findings: RuleFindings;
  facts: Fact[];
  handoff: Handoff;
  route: Route;
  extraction: Extraction;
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
