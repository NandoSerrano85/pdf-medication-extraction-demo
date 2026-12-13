import type { CaseDetail, CaseSummary, Rect } from "./types";

async function read<T>(response: Response): Promise<T> {
  if (!response.ok) {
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

export async function locate(caseId: string, page: number, query: string): Promise<Rect[]> {
  const params = new URLSearchParams({ page: String(page), q: query });
  const body = await read<{ rects: Rect[] }>(
    await fetch(`/api/cases/${caseId}/locate?${params.toString()}`),
  );
  return body.rects;
}

export async function postDecision(
  caseId: string,
  reviewer: string,
  body: {
    medication_id: string;
    field: string;
    action: "edit" | "approve" | "reject";
    value?: string;
  },
): Promise<CaseDetail> {
  return read<CaseDetail>(
    await fetch(`/api/cases/${caseId}/decisions`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Reviewer": reviewer,
      },
      body: JSON.stringify({ ...body, reviewer }),
    }),
  );
}

export async function resetCase(caseId: string, reviewer: string): Promise<CaseDetail> {
  return read<CaseDetail>(
    await fetch(`/api/cases/${caseId}/reset`, {
      method: "POST",
      headers: { "X-Reviewer": reviewer },
    }),
  );
}
