import { useState } from "react";
import { fieldText, formatWhen } from "../lib/format";
import type { CaseDetail, Evidence, FieldKey, Medication } from "../types";
import { Findings } from "./Findings";

interface Props {
  detail: CaseDetail;
  canRoute: boolean;
  selectedId: string | null;
  onFocus: (medication: Medication, field: FieldKey) => void;
  onEvidence: (evidence: Evidence) => void;
  onRoute: (status: "clinical_review" | "ready", note: string) => Promise<void>;
}

// What the adjuster needs to know before routing: how much is still open.
export function evidenceCounts(detail: CaseDetail) {
  const medications = detail.extraction.medications;
  const active = medications.filter((item) => item.medication_name.human_status !== "rejected");
  return {
    medications: active.length,
    waiting: medications.filter((item) => item.review_required).length,
    flags: detail.findings.flag_count,
    unreviewedFlags: detail.findings.findings.filter(
      (item) => item.status === "flag" && item.unreviewed,
    ).length,
  };
}

// The same wording the clinical screen uses, so a date or a drug name never
// reads one way on one screen and another way on the next.
function show(medication: Medication, field: FieldKey): string {
  return fieldText(field, medication[field].raw, medication[field].normalized) || "—";
}

export function AdjusterColumn({ detail, canRoute, selectedId, onFocus, onEvidence, onRoute }: Props) {
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const counts = evidenceCounts(detail);
  const route = detail.route;

  async function send(status: "clinical_review" | "ready") {
    setBusy(true);
    setFailure(null);
    try {
      await onRoute(status, note);
      setNote("");
    } catch (err) {
      setFailure(err instanceof Error ? err.message : "The case was not routed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <aside className="review adjuster">
      <section className="findings">
        <div className="med-head">
          <h3>Case status</h3>
          <span className={route.status === "new" ? "pill" : "pill edit"}>{route.label}</span>
        </div>
        {route.by ? (
          <p className="findings-note">
            By {route.by}
            {route.ts ? `, ${formatWhen(route.ts)}` : ""}
            {route.note ? `. Note: ${route.note}` : ""}
          </p>
        ) : null}
        <div className="tiles">
          <div>
            <strong>{counts.medications}</strong>
            <span>medications</span>
          </div>
          <div className={counts.waiting ? "warn" : ""}>
            <strong>{counts.waiting}</strong>
            <span>waiting for clinical review</span>
          </div>
          <div className={counts.flags ? "warn" : ""}>
            <strong>{counts.flags}</strong>
            <span>rule flags</span>
          </div>
        </div>
      </section>

      <section className="findings">
        <div className="med-head">
          <h3>Request</h3>
        </div>
        {detail.facts.length === 0 ? (
          <p className="empty">No labeled request details were found in this packet.</p>
        ) : (
          <dl className="facts">
            {detail.facts.map((fact) => (
              <div key={fact.label}>
                <dt>{fact.label}</dt>
                <dd>
                  {fact.value}
                  <button
                    type="button"
                    className="page-chip"
                    onClick={() =>
                      onEvidence({
                        medication_id: null,
                        medication_name: fact.label,
                        page: fact.page,
                        source_text: fact.source_text,
                      })
                    }
                  >
                    Page {fact.page}
                  </button>
                </dd>
              </div>
            ))}
          </dl>
        )}
      </section>

      <Findings findings={detail.findings} onEvidence={onEvidence} />

      <section className="findings">
        <div className="med-head">
          <h3>Medications</h3>
        </div>
        <table className="med-table">
          <thead>
            <tr>
              <th>Medication</th>
              <th>Dose and frequency</th>
              <th>Started</th>
              <th>Page</th>
            </tr>
          </thead>
          <tbody>
            {detail.extraction.medications.map((medication) => (
              <tr key={medication.id} className={medication.id === selectedId ? "selected" : ""}>
                <td>
                  <strong>
                    {show(medication, "medication_name")}
                  </strong>
                  <span>{show(medication, "prescriber")}</span>
                  {medication.review_required ? (
                    <span className="pill warn">Waiting for clinical review</span>
                  ) : null}
                  {medication.medication_name.human_status === "rejected" ? (
                    <span className="pill bad">Marked wrong</span>
                  ) : null}
                </td>
                <td>
                  {show(medication, "dose")}
                  <span>{show(medication, "frequency")}</span>
                </td>
                <td>{show(medication, "start_date")}</td>
                <td>
                  {medication.source_page ? (
                    <button
                      type="button"
                      className="page-chip"
                      onClick={() => onFocus(medication, "medication_name")}
                    >
                      Page {medication.source_page}
                    </button>
                  ) : (
                    "—"
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section className="findings">
        <div className="med-head">
          <h3>Route this case</h3>
        </div>
        <p className="findings-note">
          Routing records where the case goes next. It does not approve or deny the request.
        </p>
        {failure ? <div className="banner bad">{failure}</div> : null}
        {canRoute ? (
          <>
            <textarea
              aria-label="Note for the next reader"
              placeholder="Note for the next reader (optional)"
              value={note}
              maxLength={500}
              rows={2}
              onChange={(event) => setNote(event.target.value)}
            />
            <div className="actions">
              <button
                type="button"
                className="btn primary"
                disabled={busy}
                onClick={() => send("clinical_review")}
              >
                Send to clinical review
              </button>
              <button
                type="button"
                className="btn"
                disabled={busy || counts.waiting > 0}
                title={
                  counts.waiting > 0
                    ? "Values are still waiting for clinical review"
                    : "Every value has passed the checks or been reviewed"
                }
                onClick={() => send("ready")}
              >
                Mark evidence ready
              </button>
            </div>
            {counts.waiting > 0 ? (
              <div className="reasons">
                Evidence cannot be marked ready while {counts.waiting} medication
                {counts.waiting === 1 ? " has" : "s have"} values waiting for clinical review.
              </div>
            ) : null}
          </>
        ) : (
          <p className="empty">Only the adjuster role can route a case.</p>
        )}
      </section>
    </aside>
  );
}
