import type { BackupStatus } from "./components/Backups";
import type {
  FieldKey,
  AccessEntry,
  AskAnswer,
  AskScope,
  CaseDetail,
  PatientRecordRow,
  CaseSummary,
  Decision,
  MyPrescriptions,
  OrderAnswer,
  OrderDraft,
  PriorAuthDraft,
  Rect,
  User,
} from "./types";

// Thrown when the session is missing or has expired, so the app can show the
// sign-in form instead of an error banner.
export class SignedOutError extends Error {}

// Thrown at sign-in when the password was right and the account also needs
// the code from an authenticator app (or the code typed was not accepted).
export class CodeNeededError extends Error {}

// What a person is told when a request fails without a message of its own.
// The cause is named only when it is known, and success is never assumed.
export const DROPPED =
  "The connection dropped. Check your connection and try again.";

export function plainFailure(status: number): string {
  if (status >= 500) return "The service had a problem. Try again in a moment.";
  if (status === 403) return "Your sign-in is not allowed to do this.";
  if (status === 404) return "This is no longer here. Reload to see the current list.";
  if (status === 413) return "The file is too large.";
  if (status === 429) return "Too many tries. Wait a minute, then try again.";
  return "That was not accepted.";
}

// Every request goes through here, so a lost connection reads the same
// everywhere instead of as the browser's own "Failed to fetch".
async function call(input: string, init?: RequestInit): Promise<Response> {
  try {
    return await fetch(input, init);
  } catch {
    throw new Error(DROPPED);
  }
}

async function read<T>(response: Response): Promise<T> {
  if (!response.ok) {
    if (response.status === 401 && !response.url.endsWith("/api/login")) {
      throw new SignedOutError("Sign in to continue");
    }
    let detail = plainFailure(response.status);
    try {
      const body = (await response.json()) as { detail?: unknown };
      // Only a sentence the server wrote for a person is shown.
      if (typeof body.detail === "string" && body.detail) detail = body.detail;
    } catch {
      // The body was not JSON.
    }
    if (response.headers.get("X-Second-Step") === "code") throw new CodeNeededError(detail);
    throw new Error(detail || "Request failed");
  }
  return (await response.json()) as T;
}

// Who is signed in, and how long the session may sit idle before it ends.
export interface SignedIn {
  user: User;
  idle_seconds: number;
  // Set when a recovery code stood in for the authenticator code: how many
  // unused ones the person has left.
  recovery_codes_left?: number;
}

export async function fetchMe(): Promise<SignedIn> {
  return read<SignedIn>(await call("/api/me"));
}

export async function login(
  username: string,
  password: string,
  code?: string,
): Promise<SignedIn> {
  return read<SignedIn>(
    await call("/api/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(code ? { username, password, code } : { username, password }),
    }),
  );
}

export interface Account {
  username: string;
  name: string;
  role: string;
  // Whether the account also needs a code from an authenticator app.
  second_step: boolean;
  // Refused right now after too many failed sign-ins.
  locked: boolean;
  // Turned off by an admin. The person cannot sign in.
  disabled?: boolean;
  // "file": as written in the accounts file. "screen": made or changed here.
  source?: "file" | "screen";
  // Every patient, not only the ones assigned to this person.
  sees_all?: boolean;
  // How many unused recovery codes the person holds. Never the codes.
  recovery_codes?: number;
  // Patients and single packets assigned to this person.
  assigned?: number;
}

// An account that was removed. It stays on record so a name in the change
// log can always be traced to one person.
export interface RemovedAccount {
  username: string;
  name: string;
  role: string;
  removed_at?: string | null;
  removed_by?: string | null;
}

export interface AccountList {
  code_required: boolean;
  // Whether this server can keep changes made from the screen.
  editable?: boolean;
  roles?: string[];
  accounts: Account[];
  removed?: RemovedAccount[];
}

// What the server shows once after adding an account or resetting part of it.
export interface AccountSecrets {
  username: string;
  password?: string;
  totp_secret?: string;
  totp_uri?: string;
  // After a role change: the new role and the one before it.
  role?: string;
  was?: string;
  // After a removal: the person's printed name.
  name?: string;
  // How many patients were taken off the person by the change.
  unassigned?: number;
}

export type AccountAction =
  | "reset_password"
  | "reset_code"
  | "disable"
  | "enable"
  | "all_patients"
  | "assigned_only"
  | "set_role"
  | "remove";

// A nurse, doctor or adjuster an admin can assign patients to.
export interface AssignablePerson {
  username: string;
  name: string;
  role: string;
  sees_all: boolean;
  // How many patients are assigned to them.
  patients: number;
}

// One patient on the assignment screen, or one packet whose name was not read.
export interface AssignmentRow {
  id: string;
  kind: "patient" | "packet";
  name: string | null;
  title: string | null;
  date_of_birth: string | null;
  record_number: string | null;
  packets: number;
  // Usernames assigned to the patient.
  people: string[];
  // Usernames who hold single packets of the patient, with how many.
  packet_people: Record<string, number>;
}

export interface AssignmentList {
  people: AssignablePerson[];
  total: number;
  unassigned: number;
  found: number;
  rows: AssignmentRow[];
}

export interface AssignmentSearch {
  q: string;
  unassigned: boolean;
}

// The search travels in the body, so a patient's name is in no address.
export async function findAssignments(search: AssignmentSearch): Promise<AssignmentList> {
  return read<AssignmentList>(await sendJson("/api/assignments/find", search));
}

export async function changeAssignments(
  username: string,
  action: "assign" | "unassign",
  target: { ids: string[] } | ({ everyone_found: true } & AssignmentSearch),
): Promise<{ rows: number; changed: number }> {
  return read<{ rows: number; changed: number }>(
    await sendJson("/api/assignments", { username, action, ...target }),
  );
}

// Whether backups ran, were copied off the disk, and are tested. Admin only.
export async function fetchBackups(): Promise<BackupStatus> {
  return read<BackupStatus>(await call("/api/backups"));
}

export async function fetchAccounts(): Promise<AccountList> {
  return read<AccountList>(await call("/api/accounts"));
}

function sendJson(url: string, body: unknown): Promise<Response> {
  return call(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export async function addAccount(
  username: string,
  name: string,
  role: string,
): Promise<AccountSecrets> {
  return read<AccountSecrets>(await sendJson("/api/accounts", { username, name, role }));
}

export async function changeAccount(
  username: string,
  action: AccountAction,
  role?: string,
): Promise<AccountSecrets> {
  return read<AccountSecrets>(
    await sendJson(
      `/api/accounts/${encodeURIComponent(username)}`,
      role ? { action, role } : { action },
    ),
  );
}

// Whether the signed-in person can have recovery codes, and how many unused
// ones they hold.
export interface RecoveryStatus {
  available: boolean;
  left: number;
  size: number;
}

export async function fetchRecoveryStatus(): Promise<RecoveryStatus> {
  return read<RecoveryStatus>(await call("/api/me/recovery-codes"));
}

// A new set of recovery codes, shown once. Any earlier set stops working.
export async function makeRecoveryCodes(current: string): Promise<string[]> {
  const made = await read<{ codes: string[] }>(
    await sendJson("/api/me/recovery-codes", { current }),
  );
  return made.codes;
}

export async function changeOwnPassword(current: string, next: string): Promise<void> {
  await read<{ ok: boolean }>(await sendJson("/api/me/password", { current, new: next }));
}

export async function logout(reason?: "idle"): Promise<void> {
  await call(reason ? `/api/logout?reason=${reason}` : "/api/logout", { method: "POST" });
}

export interface UploadStatus {
  case_id: string;
  file?: string | null;
  // The name the file arrived with. The packet id and stored file are neutral.
  name?: string | null;
  status: "reading" | "ready" | "failed";
  detail: string | null;
}

// Send one document. The server stores it and answers at once.
// It is read afterwards: ask uploadStatus how that is going. The file's name
// travels in a header, not in the address, so it stays out of server logs.
export async function uploadFile(file: File): Promise<UploadStatus> {
  return read<UploadStatus>(
    await call("/api/inbox?background=1", {
      method: "POST",
      headers: {
        "Content-Type": "application/octet-stream",
        "X-File-Name": encodeURIComponent(file.name),
      },
      body: file,
    }),
  );
}

// Files that are still being read, and those that could not be read.
// With many files waiting the server sends the first rows, failures first,
// and says how many more there are.
export interface WaitingUploads {
  uploads: UploadStatus[];
  more: number;
  // Every file being read, including those no row was sent for.
  reading?: number;
}

export async function fetchUploads(): Promise<WaitingUploads> {
  const body = await read<{ uploads: UploadStatus[]; more?: number; reading?: number }>(
    await call("/api/inbox"),
  );
  return { uploads: body.uploads, more: body.more ?? 0, reading: body.reading };
}

// Take a file that could not be read off the list.
export async function dismissUpload(caseId: string): Promise<void> {
  await read<unknown>(await call(`/api/inbox/${caseId}`, { method: "DELETE" }));
}

export async function fetchAccessLog(): Promise<AccessEntry[]> {
  return (await read<{ entries: AccessEntry[] }>(await call("/api/access-log"))).entries;
}

export async function fetchCases(): Promise<CaseSummary[]> {
  const body = await read<{ cases: CaseSummary[] }>(await call("/api/cases"));
  return body.cases;
}

// What a person reads when a packet cannot be opened, for example from a
// link: the cause is not known here, so each likely one is named.
export const NOT_OPENED =
  "The link may be mistyped, the packet may have been removed, or your sign-in may not be allowed to open it. Find it under All packets.";

export async function fetchCase(caseId: string): Promise<CaseDetail> {
  const response = await call(`/api/cases/${encodeURIComponent(caseId)}`);
  if (response.status === 404 || response.status === 403) throw new Error(NOT_OPENED);
  return read<CaseDetail>(response);
}

export function pageImageUrl(caseId: string, page: number, stamp: string): string {
  return `/api/cases/${caseId}/pages/${page}.png?v=${encodeURIComponent(stamp)}`;
}

export function handoffCsvUrl(caseId: string, recipient: string): string {
  return `/api/cases/${caseId}/handoff/${recipient}.csv`;
}

// The review record: every value, who decided what, and the pages.
export function recordUrl(caseId: string, kind: "pdf" | "csv"): string {
  return `/api/cases/${caseId}/record.${kind}`;
}

export function audioUrl(caseId: string, stamp: string): string {
  return `/api/cases/${caseId}/audio?v=${encodeURIComponent(stamp)}`;
}

// Where a cited snippet is: boxes on a page.
// What a typed value would be saved as, or null when it is not understood and
// would be kept exactly as typed. The text goes in the body, not the URL, so
// it is not written to a server or proxy log. The signal cancels a request
// whose answer is no longer wanted.
// Tells the server a hand-off list is being copied, so it reaches the access
// log the same way a download does. Called before the text is copied.
export async function logHandoffCopy(caseId: string, recipient: string): Promise<void> {
  await read<{ ok: boolean }>(
    await fetch(`/api/cases/${caseId}/handoff/${recipient}/copied`, { method: "POST" }),
  );
}

export async function previewValue(
  field: FieldKey,
  value: string,
  signal?: AbortSignal,
): Promise<string | null> {
  const body = await read<{ normalized: string | null }>(
    await fetch("/api/normalize", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ field, value }),
      signal,
    }),
  );
  return body.normalized;
}

export async function locate(
  caseId: string,
  page: number,
  query: string,
): Promise<{ rects: Rect[] }> {
  // Sent in the body, not the address: the snippet is document text, and
  // addresses end up in server logs.
  const body = await read<{ rects: Rect[] }>(
    await call(`/api/cases/${caseId}/locate`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ page, q: query }),
    }),
  );
  return { rects: body.rects };
}

// A question about the open packet. Sent in the body for the same reason.
export async function askPacket(
  caseId: string,
  question: string,
  scope: AskScope = "packet",
): Promise<AskAnswer> {
  return read<AskAnswer>(
    await call(`/api/cases/${caseId}/ask`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question, scope }),
    }),
  );
}

export async function postDecision(
  caseId: string,
  body: Decision,
): Promise<CaseDetail> {
  return read<CaseDetail>(
    await call(`/api/cases/${caseId}/decisions`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  );
}

export async function postRoute(
  caseId: string,
  status: "clinical_review" | "ready",
  note: string,
): Promise<CaseDetail> {
  return read<CaseDetail>(
    await call(`/api/cases/${caseId}/route`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ status, note }),
    }),
  );
}

// Say that one medication history check was checked against its page, or
// take that back.
export async function postHistoryCheck(
  caseId: string,
  key: string,
  action: "confirm" | "reopen",
): Promise<CaseDetail> {
  return read<CaseDetail>(
    await call(`/api/cases/${caseId}/checks`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ key, action }),
    }),
  );
}

async function postJson<T>(url: string, body: unknown): Promise<T> {
  return read<T>(
    await call(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  );
}

// Confirm or correct the patient's name on a packet, or take that back.
// ``also`` gives the same name to other packets read the same way.
export async function postPatientName(
  caseId: string,
  action: "set" | "undo",
  name?: string,
  also: string[] = [],
): Promise<CaseDetail> {
  return postJson<CaseDetail>(`/api/cases/${caseId}/patient`, { action, name, also });
}

export type PatientRecordAction = "merge" | "split" | "place" | "apart" | "undo";

// Merge another patient record into this packet's, move this packet out to a
// record of its own, put a packet with no record into one, note that two
// records are different people, or undo one of those.
export async function postPatientRecord(
  caseId: string,
  action: PatientRecordAction,
  target?: { other?: string; change?: string },
): Promise<CaseDetail> {
  return postJson<CaseDetail>(`/api/cases/${caseId}/patient-record`, { action, ...target });
}

// Patient records by name, date of birth or record number. The search
// travels in the body, so a patient's name is in no address.
export async function findPatientRecords(
  q: string,
): Promise<{ rows: PatientRecordRow[]; found: number }> {
  return postJson(`/api/patient-records/find`, { q });
}

// A doctor clears a history or opioid warning with a reason, or puts it back.
export async function postWarning(
  caseId: string,
  key: string,
  action: "clear" | "restore",
  reason = "",
): Promise<CaseDetail> {
  return postJson<CaseDetail>(`/api/cases/${caseId}/warnings`, { key, action, reason });
}

// Send a case's ready medications outward, or try a failed message again.
export async function postSend(
  caseId: string,
  recipient: string,
  retryId?: string,
): Promise<CaseDetail> {
  const url = retryId
    ? `/api/cases/${caseId}/sends/${encodeURIComponent(retryId)}/retry`
    : `/api/cases/${caseId}/send/${recipient}`;
  return postJson<CaseDetail>(url, {});
}

// A doctor's final approval of the medication list, or its withdrawal.
export async function postSignOff(
  caseId: string,
  action: "sign" | "withdraw",
  note = "",
): Promise<CaseDetail> {
  return postJson<CaseDetail>(`/api/cases/${caseId}/sign-off`, { action, note });
}

// A doctor's answer on a medication that names them as prescriber.
export async function postPrescription(
  caseId: string,
  medicationId: string,
  action: "confirm" | "dispute" | "reopen",
  note = "",
): Promise<CaseDetail> {
  return postJson<CaseDetail>(`/api/cases/${caseId}/prescriptions`, {
    medication_id: medicationId,
    action,
    note,
  });
}

// A doctor writes a new order on a packet. Without ``confirm`` the server
// answers with the warnings instead of saving when there are any.
export async function postOrder(
  caseId: string,
  draft: OrderDraft,
  confirm: boolean,
): Promise<OrderAnswer> {
  return postJson<OrderAnswer>(`/api/cases/${caseId}/orders`, { ...draft, confirm });
}

// A doctor takes an order written in the app off the packet.
export async function postCancelOrder(
  caseId: string,
  medicationId: string,
  reason: string,
): Promise<CaseDetail> {
  return postJson<CaseDetail>(`/api/cases/${caseId}/orders/cancel`, {
    medication_id: medicationId,
    reason,
  });
}

// Prepare a prior authorization request for one medication, or take it back.
export async function postPriorAuth(
  caseId: string,
  medicationId: string,
  action: "prepare" | "withdraw",
  draft?: PriorAuthDraft,
): Promise<CaseDetail> {
  return postJson<CaseDetail>(`/api/cases/${caseId}/prior-auth`, {
    medication_id: medicationId,
    action,
    ...(draft ?? {}),
  });
}

export function priorAuthPdfUrl(caseId: string, medicationId: string): string {
  return `/api/cases/${caseId}/prior-auth/${encodeURIComponent(medicationId)}.pdf`;
}

export async function fetchMyPrescriptions(): Promise<MyPrescriptions> {
  return read<MyPrescriptions>(await call("/api/my-prescriptions"));
}

export async function resetCase(caseId: string): Promise<CaseDetail> {
  return read<CaseDetail>(await call(`/api/cases/${caseId}/reset`, { method: "POST" }));
}
