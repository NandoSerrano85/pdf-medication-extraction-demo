import type { AccessEntry, CaseDetail, CaseSummary, Decision, FieldKey, Rect, User } from "./types";

// Thrown when the session is missing or has expired, so the app can show the
// sign-in form instead of an error banner.
export class SignedOutError extends Error {}

async function read<T>(response: Response): Promise<T> {
  if (!response.ok) {
    if (response.status === 401 && !response.url.endsWith("/api/login")) {
      throw new SignedOutError("Sign in to continue");
    }
    let detail = response.statusText;
    try {
      const body = (await response.json()) as { detail?: string };
      if (body.detail) detail = body.detail;
    } catch {
      // The body was not JSON.
    }
    throw new Error(detail || "Request failed");
  }
  return (await response.json()) as T;
}

export async function fetchMe(): Promise<User> {
  return (await read<{ user: User }>(await fetch("/api/me"))).user;
}

export async function login(username: string, password: string): Promise<User> {
  const body = await read<{ user: User }>(
    await fetch("/api/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username, password }),
    }),
  );
  return body.user;
}

export async function logout(): Promise<void> {
  await fetch("/api/logout", { method: "POST" });
}

export async function fetchAccessLog(): Promise<AccessEntry[]> {
  return (await read<{ entries: AccessEntry[] }>(await fetch("/api/access-log"))).entries;
}

export async function fetchCases(): Promise<CaseSummary[]> {
  const body = await read<{ cases: CaseSummary[] }>(await fetch("/api/cases"));
  return body.cases;
}

export async function fetchCase(caseId: string): Promise<CaseDetail> {
  return read<CaseDetail>(await fetch(`/api/cases/${caseId}`));
}

export function pageImageUrl(caseId: string, page: number, stamp: string): string {
  return `/api/cases/${caseId}/pages/${page}.png?v=${encodeURIComponent(stamp)}`;
}

export function handoffCsvUrl(caseId: string, recipient: string): string {
  return `/api/cases/${caseId}/handoff/${recipient}.csv`;
}

// Where a piece of source text sits on a page. The text is copied from the
// document, so it goes in the body, not the URL, and is not written to a
// server or proxy log.
export async function locate(caseId: string, page: number, text: string): Promise<Rect[]> {
  const body = await read<{ rects: Rect[] }>(
    await fetch(`/api/cases/${caseId}/locate`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ page, text }),
    }),
  );
  return body.rects;
}

export async function postDecision(
  caseId: string,
  body: Decision,
): Promise<CaseDetail> {
  return read<CaseDetail>(
    await fetch(`/api/cases/${caseId}/decisions`, {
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
    await fetch(`/api/cases/${caseId}/route`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ status, note }),
    }),
  );
}

export async function resetCase(caseId: string): Promise<CaseDetail> {
  return read<CaseDetail>(await fetch(`/api/cases/${caseId}/reset`, { method: "POST" }));
}

// Tells the server a hand-off list is being copied, so it reaches the access
// log the same way a download does. Called before the text is copied.
export async function logHandoffCopy(caseId: string, recipient: string): Promise<void> {
  await read<{ ok: boolean }>(
    await fetch(`/api/cases/${caseId}/handoff/${recipient}/copied`, { method: "POST" }),
  );
}

// What a typed value would be saved as. Null means it is not recognized and
// would be kept exactly as typed. The text goes in the body, not the URL, so
// it is not written to a server or proxy log. The signal cancels a request
// whose answer is no longer wanted.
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
