import { useEffect, useMemo, useRef, useState } from "react";
import {
  fetchCase,
  fetchCases,
  fetchMe,
  locate,
  logout,
  postDecision,
  postRoute,
  resetCase,
  SignedOutError,
} from "./api";
import { AccessLog } from "./components/AccessLog";
import { AdjusterColumn } from "./components/AdjusterColumn";
import { Login } from "./components/Login";
import { PageView } from "./components/PageView";
import { ReviewColumn } from "./components/ReviewColumn";
import { formatUsd } from "./lib/format";
import type { CaseDetail, CaseSummary, Evidence, FieldKey, Medication, Rect, User } from "./types";

const SET_LABELS: Record<string, string> = {
  messy: "Messy layout",
  holdout: "Held out",
  inbox: "Inbox",
};

export function App() {
  const [cases, setCases] = useState<CaseSummary[]>([]);
  const [caseId, setCaseId] = useState<string | null>(null);
  const [detail, setDetail] = useState<CaseDetail | null>(null);
  // undefined while the session is being checked, null when signed out.
  const [user, setUser] = useState<User | null | undefined>(undefined);
  // Which screen is showing. It follows the role at sign-in and can be
  // switched. What a role may change is enforced by the server either way.
  const [screen, setScreen] = useState<"adjuster" | "clinical">("clinical");
  const [page, setPage] = useState(1);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [selectedField, setSelectedField] = useState<FieldKey | null>(null);
  const [snippet, setSnippet] = useState("");
  const [jump, setJump] = useState(0);
  const [rects, setRects] = useState<Rect[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  // The case on screen now. A save that returns after the reviewer switched
  // cases must not replace the new case with the old one.
  const currentCase = useRef<string | null>(null);
  currentCase.current = caseId;

  function fail(err: Error) {
    if (err instanceof SignedOutError) setUser(null);
    else setError(err.message || "The review API is not running.");
  }

  useEffect(() => {
    fetchMe()
      .then(signedIn)
      .catch((err: Error) => {
        setUser(null);
        if (!(err instanceof SignedOutError)) setError(err.message);
      });
  }, []);

  useEffect(() => {
    if (!user) return;
    setLoading(true);
    setError(null);
    fetchCases()
      .then((rows) => {
        setCases(rows);
        setCaseId((current) => current || rows[0]?.case_id || null);
      })
      .catch(fail)
      .finally(() => setLoading(false));
  }, [user]);

  // Change the case and the page in one update. The next case may have fewer
  // pages, and the old page number must not be requested for it.
  function openCase(next: string) {
    if (next === caseId) return;
    setDetail(null);
    setPage(1);
    setSnippet("");
    setSelectedId(null);
    setCaseId(next);
  }

  function signedIn(next: User) {
    setUser(next);
    setScreen(next.role === "adjuster" ? "adjuster" : "clinical");
  }

  async function route(status: "clinical_review" | "ready", note: string) {
    if (!caseId) return;
    applySaved(caseId, await postRoute(caseId, status, note));
  }

  async function signOut() {
    await logout();
    setUser(null);
    setDetail(null);
    setCases([]);
    setCaseId(null);
  }

  useEffect(() => {
    if (!caseId || !user) return;
    let cancel = false;
    setError(null);
    setRects([]);
    setSnippet("");
    fetchCase(caseId)
      .then((next) => {
        if (cancel) return;
        setDetail(next);
        const first = next.extraction.medications[0];
        setPage(first?.source_page || 1);
        setSelectedId(first?.id || null);
        setSelectedField(first ? "medication_name" : null);
        setSnippet(first?.medication_name.source_text || first?.source_text || "");
      })
      .catch((err: Error) => {
        if (!cancel) fail(err);
      });
    return () => {
      cancel = true;
    };
  }, [caseId, user]);

  useEffect(() => {
    if (!caseId || !snippet) {
      setRects([]);
      return;
    }
    setRects([]);
    let cancel = false;
    locate(caseId, page, snippet)
      .then((found) => {
        if (!cancel) setRects(found);
      })
      .catch(() => {
        if (!cancel) setRects([]);
      });
    return () => {
      cancel = true;
    };
  }, [caseId, page, snippet]);

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (!detail) return;
      const target = event.target as HTMLElement | null;
      if (target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA")) return;
      if (event.key === "ArrowLeft") setPage((current) => Math.max(1, current - 1));
      if (event.key === "ArrowRight") {
        setPage((current) => Math.min(detail.extraction.page_count, current + 1));
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [detail]);

  function focus(medication: Medication, field: FieldKey) {
    const cell = medication[field];
    setSelectedId(medication.id);
    setSelectedField(field);
    setSnippet(cell.source_text || medication.source_text || "");
    setJump((value) => value + 1);
    if (cell.page) setPage(cell.page);
    else if (medication.source_page) setPage(medication.source_page);
  }

  function focusEvidence(evidence: Evidence) {
    if (!evidence.page) return;
    setSelectedId(evidence.medication_id);
    setSelectedField(evidence.medication_id ? "medication_name" : null);
    setSnippet(evidence.source_text);
    setJump((value) => value + 1);
    setPage(evidence.page);
  }

  async function decide(
    medicationId: string,
    field: FieldKey,
    action: "edit" | "approve" | "reject",
    value?: string,
  ) {
    if (!caseId) return;
    const next = await postDecision(caseId, {
      medication_id: medicationId,
      field,
      action,
      value,
    });
    applySaved(caseId, next);
  }

  async function reset() {
    if (!caseId) return;
    applySaved(caseId, await resetCase(caseId));
  }

  function applySaved(savedCase: string, next: CaseDetail) {
    setCases((rows) =>
      rows.map((row) =>
        row.case_id === savedCase
          ? {
              ...row,
              needs_review: next.extraction.medications.filter((item) => item.review_required).length,
              rule_flags: next.findings.flag_count,
              route: next.route.status,
            }
          : row,
      ),
    );
    if (currentCase.current === savedCase) setDetail(next);
  }

  const pageMeta = detail?.extraction.pages.find((item) => item.page === page);
  // A fresh image URL for every look at a page, so the browser asks the server
  // each time and the view reaches the access log.
  const viewStamp = useMemo(() => `${Date.now()}`, [caseId, page, user?.username]);

  if (user === undefined) return <div className="login" />;
  if (user === null) return <Login onSignedIn={signedIn} />;
  const canReview = user.permissions.includes("review");

  return (
    <div className="app">
      <aside className="sidebar">
        <div className="brand">
          <div className="mark">Rx</div>
          <div>
            <h1>MedExtract</h1>
            <p>Citation-first review</p>
          </div>
        </div>
        <div className="case-list">
          {cases.map((item) => (
            <button
              key={item.case_id}
              type="button"
              className={item.case_id === caseId ? "active" : ""}
              onClick={() => openCase(item.case_id)}
            >
              <strong>{item.title}</strong>
              {item.set !== "core" ? <em className="set-tag">{SET_LABELS[item.set] || item.set}</em> : null}
              <span>
                {item.medication_count} medications
                {item.needs_review ? ` · ${item.needs_review} to review` : ""}
                {item.rule_flags ? ` · ${item.rule_flags} rule ${item.rule_flags === 1 ? "flag" : "flags"}` : ""}
                {item.route === "clinical_review" ? " · in clinical review" : ""}
                {item.route === "ready" ? " · evidence ready" : ""}
                {item.estimated_cost_usd != null
                  ? ` · ${formatUsd(item.estimated_cost_usd)}${item.hypothetical ? " hyp." : ""}`
                  : ""}
              </span>
            </button>
          ))}
        </div>
        <p className="foot">Synthetic packets only. Not a medical device and not for real patient files.</p>
      </aside>

      <main className="stage">
        <div className="topbar">
          <div>
            <p className="kicker">Synthetic fictional record</p>
            <h2>{detail?.title || "Review"}</h2>
            <p className="summary">{detail?.summary}</p>
          </div>
          <div className="screens" role="tablist" aria-label="Screen">
            <button
              type="button"
              role="tab"
              aria-selected={screen === "adjuster"}
              className={screen === "adjuster" ? "active" : ""}
              onClick={() => setScreen("adjuster")}
            >
              Adjuster
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={screen === "clinical"}
              className={screen === "clinical" ? "active" : ""}
              onClick={() => setScreen("clinical")}
            >
              Clinical reviewer
            </button>
          </div>
          <div className="reviewer">
            Signed in as
            <strong>{user.name}</strong>
            <span className="pill">{user.role}</span>
            <button type="button" className="mini" onClick={signOut}>
              Sign out
            </button>
          </div>
        </div>
        {error ? <div className="banner bad">{error}. Start the API with make serve.</div> : null}
        {detail?.review_stale ? (
          <div className="banner">
            A newer extraction exists on disk. Reset edits to load it. Current corrections stay in the audit log.
          </div>
        ) : null}
        {detail ? (
          <div className="banner neutral">{detail.extraction.disclaimer}</div>
        ) : null}
        {loading ? <p>Loading cases…</p> : null}
        {detail && caseId ? (
          <PageView
            caseId={caseId}
            stamp={viewStamp}
            page={page}
            pageCount={detail.extraction.page_count}
            kind={pageMeta?.kind || "text"}
            rects={rects}
            cited={Boolean(selectedId)}
            snippet={snippet}
            jump={jump}
            onPage={setPage}
          />
        ) : null}
        {user.permissions.includes("access_log") ? <AccessLog refreshKey={`${caseId}-${page}`} /> : null}
        {detail?.extraction.warnings.length ? (
          <div className="banner">
            {detail.extraction.warnings.join(" ")}
          </div>
        ) : null}
      </main>

      {detail && screen === "adjuster" ? (
        <AdjusterColumn
          key={caseId}
          detail={detail}
          canRoute={user.permissions.includes("route")}
          selectedId={selectedId}
          onFocus={focus}
          onEvidence={focusEvidence}
          onRoute={route}
        />
      ) : detail ? (
        <ReviewColumn
          key={caseId}
          detail={detail}
          selectedId={selectedId}
          selectedField={selectedField}
          onFocus={focus}
          onEvidence={focusEvidence}
          canReview={canReview}
          onDecide={decide}
          onReset={reset}
        />
      ) : (
        <aside className="review" />
      )}
    </div>
  );
}
