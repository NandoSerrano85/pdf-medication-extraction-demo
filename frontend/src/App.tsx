import { useEffect, useRef, useState } from "react";
import { fetchCase, fetchCases, locate, postDecision, resetCase } from "./api";
import { PageView } from "./components/PageView";
import { ReviewColumn } from "./components/ReviewColumn";
import { attentionFirst, isFinished, nextCase, worklist } from "./lib/review";
import type {
  CaseDetail,
  CaseSummary,
  Decision,
  DecisionAction,
  FieldKey,
  Medication,
  Rect,
} from "./types";
import { FIELD_KEYS } from "./types";

export function App() {
  const [cases, setCases] = useState<CaseSummary[]>([]);
  const [caseId, setCaseId] = useState<string | null>(null);
  const [detail, setDetail] = useState<CaseDetail | null>(null);
  const [reviewer, setReviewer] = useState(
    () => localStorage.getItem("medextract-reviewer") || "demo-reviewer",
  );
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

  useEffect(() => {
    fetchCases()
      .then((rows) => {
        // Sorted once, so the list does not move under you while you work.
        const sorted = worklist(rows);
        setCases(sorted);
        const first = sorted.find((row) => row.extracted) || sorted[0];
        if (first) setCaseId(first.case_id);
      })
      .catch(() => setError("The review service is not answering"))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    if (!caseId) return;
    let cancel = false;
    setError(null);
    setRects([]);
    setSnippet("");
    fetchCase(caseId)
      .then((next) => {
        if (cancel) return;
        setDetail(next);
        const first = attentionFirst(next.extraction.medications)[0];
        setPage(first?.source_page || 1);
        setSelectedId(first?.id || null);
        setSelectedField(first ? "medication_name" : null);
        setSnippet(first?.medication_name.source_text || first?.source_text || "");
      })
      .catch((err: Error) => {
        if (!cancel) setError(err.message);
      });
    return () => {
      cancel = true;
    };
  }, [caseId]);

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

  // scroll is false when a value is opened for typing, so the box stays in view.
  function focus(medication: Medication, field: FieldKey, scroll = true) {
    const cell = medication[field];
    setSelectedId(medication.id);
    setSelectedField(field);
    setSnippet(cell.source_text || medication.source_text || "");
    if (scroll) setJump((value) => value + 1);
    if (cell.page) setPage(cell.page);
    else if (medication.source_page) setPage(medication.source_page);
  }

  async function decide(
    medicationId: string,
    field: FieldKey,
    action: DecisionAction,
    value?: string,
  ) {
    await decideMany([{ medication_id: medicationId, field, action, value }]);
  }

  // One request per value, in order, through the same endpoint a single
  // decision uses. If one fails, the ones already saved still show.
  async function decideMany(decisions: Decision[]) {
    if (!caseId) return;
    const target = caseId;
    let saved: CaseDetail | null = null;
    try {
      for (const decision of decisions) {
        saved = await postDecision(target, reviewer, decision);
      }
    } finally {
      if (saved) applySaved(target, saved);
    }
  }

  function openNext() {
    const next = nextCase(cases, caseId);
    if (next) setCaseId(next.case_id);
  }

  async function reset() {
    if (!caseId) return;
    applySaved(caseId, await resetCase(caseId, reviewer));
  }

  function applySaved(savedCase: string, next: CaseDetail) {
    setCases((rows) =>
      rows.map((row) =>
        row.case_id === savedCase
          ? {
              ...row,
              needs_review: next.extraction.medications.filter((item) => item.review_required).length,
              unconfirmed: next.extraction.medications.reduce(
                (sum, item) =>
                  sum + FIELD_KEYS.filter((field) => item[field].human_status === "pending").length,
                0,
              ),
            }
          : row,
      ),
    );
    if (currentCase.current === savedCase) setDetail(next);
  }

  const pageMeta = detail?.extraction.pages.find((item) => item.page === page);

  return (
    <div className="app">
      <aside className="sidebar">
        <div className="brand">
          <div className="mark">Rx</div>
          <div>
            <h1>MedExtract</h1>
            <p>Medication review</p>
          </div>
        </div>
        <div className="case-list">
          {cases.map((item) => (
            <button
              key={item.case_id}
              type="button"
              className={item.case_id === caseId ? "active" : ""}
              onClick={() => setCaseId(item.case_id)}
            >
              <strong>{item.title}</strong>
              <span>{caseLine(item)}</span>
            </button>
          ))}
        </div>
        <p className="foot">Practice packets only. Not a medical device and not for real patient files.</p>
      </aside>

      <main className="stage">
        <div className="topbar">
          <div>
            <p className="kicker">Practice record, not a real patient</p>
            <h2>{detail?.title || "Review"}</h2>
            <p className="summary">{detail?.summary}</p>
          </div>
          <label className="reviewer">
            Reviewer
            <input
              value={reviewer}
              maxLength={40}
              onChange={(event) => {
                setReviewer(event.target.value);
                localStorage.setItem("medextract-reviewer", event.target.value);
              }}
            />
          </label>
        </div>
        {error ? (
          <div className="banner bad">
            {error}. Refresh the page in a moment. If you run the demo yourself, start it with make
            serve.
          </div>
        ) : null}
        {detail?.review_stale ? (
          <div className="banner">
            This packet was processed again after you started. Choose Start over, at the bottom of
            the right-hand column, to load the new version. Your earlier changes stay in the change
            history.
          </div>
        ) : null}
        {detail ? (
          <div className="banner neutral">{detail.extraction.disclaimer}</div>
        ) : null}
        {loading ? <p>Loading packets…</p> : null}
        {detail && caseId ? (
          <PageView
            caseId={caseId}
            stamp={detail.extraction.mode}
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
        {detail && selectedId ? (
          <button
            type="button"
            className="back-to-list"
            onClick={() =>
              document
                .querySelector(".med-card.selected")
                ?.scrollIntoView({ block: "start", behavior: "smooth" })
            }
          >
            ↓ Back to the medications
          </button>
        ) : null}
        {detail?.extraction.warnings.length ? (
          <div className="banner">
            {detail.extraction.warnings.join(" ")}
          </div>
        ) : null}
      </main>

      {detail ? (
        <ReviewColumn
          key={caseId}
          detail={detail}
          selectedId={selectedId}
          selectedField={selectedField}
          next={nextCase(cases, caseId)}
          onFocus={focus}
          onDecide={decide}
          onDecideMany={decideMany}
          onNext={openNext}
          onReset={reset}
        />
      ) : (
        <aside className="review" />
      )}
    </div>
  );
}

function caseLine(item: CaseSummary): string {
  if (!item.extracted) return "Not processed yet";
  const count = `${item.medication_count} ${item.medication_count === 1 ? "medication" : "medications"}`;
  if (item.needs_review) {
    return `${count} · ${item.needs_review} ${item.needs_review === 1 ? "needs" : "need"} attention`;
  }
  if (isFinished(item)) return `✓ Finished · ${count}`;
  return `${count} · ready to confirm`;
}
