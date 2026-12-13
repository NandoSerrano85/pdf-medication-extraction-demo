import { useState } from "react";
import { displayValue, FIELD_LABELS, formatTokens, formatUsd } from "../lib/format";
import type { AuditEvent, CaseDetail, Evidence, FieldKey, Medication } from "../types";
import { FIELD_KEYS } from "../types";
import { Findings } from "./Findings";

interface Props {
  detail: CaseDetail;
  selectedId: string | null;
  selectedField: FieldKey | null;
  onFocus: (medication: Medication, field: FieldKey) => void;
  onEvidence: (evidence: Evidence) => void;
  onDecide: (
    medicationId: string,
    field: FieldKey,
    action: "edit" | "approve" | "reject",
    value?: string,
  ) => Promise<void>;
  onReset: () => Promise<void>;
  canReview: boolean;
}

export function ReviewColumn({
  detail,
  selectedId,
  selectedField,
  onFocus,
  onEvidence,
  onDecide,
  onReset,
  canReview,
}: Props) {
  const { extraction } = detail;
  const usage = extraction.usage;
  const [draft, setDraft] = useState<{ id: string; field: FieldKey; value: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);

  async function run(task: () => Promise<void>) {
    setBusy(true);
    setFailure(null);
    try {
      await task();
    } catch (err) {
      setFailure(err instanceof Error ? err.message : "The change was not saved.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <aside className="review">
      {failure ? <div className="banner bad">Not saved: {failure}</div> : null}
      {canReview ? null : (
        <div className="banner neutral">Read-only. Your role cannot change extracted values.</div>
      )}
      <div className="cost">
        <div>
          <span>{usage.hypothetical ? "Hypothetical cost" : "Estimated cost"}</span>
          <strong>{formatUsd(usage.estimated_cost_usd)}</strong>
        </div>
        <div>
          <span>
            {formatTokens(usage.input_tokens)} in / {formatTokens(usage.output_tokens)} out
          </span>
          <strong className="model-name">{usage.priced_model}</strong>
        </div>
        <p>
          {usage.hypothetical
            ? `Offline extractor (${usage.model}). No API call was made. Tokens are a character estimate. This price is the published list price for ${usage.priced_model}, not an invoice.`
            : `Token counts are from the provider. This price is a list-price estimate for ${usage.model}, not an invoice.`}
        </p>
      </div>

      {detail.route.status === "clinical_review" ? (
        <div className="banner">
          Sent to clinical review by {detail.route.by}
          {detail.route.note ? `: ${detail.route.note}` : "."}
        </div>
      ) : null}
      <Findings findings={detail.findings} onEvidence={onEvidence} />

      {extraction.medications.map((medication) => (
        <article
          key={medication.id}
          className={medication.id === selectedId ? "med-card selected" : "med-card"}
        >
          <div className="med-head">
            <h3>{displayValue(medication.medication_name.raw, medication.medication_name.normalized)}</h3>
            <div className="pills">
              <span className={reviewPill(medication).className}>{reviewPill(medication).label}</span>
            </div>
          </div>
          {FIELD_KEYS.map((field) => {
            const cell = medication[field];
            const active = medication.id === selectedId && field === selectedField;
            const editing = draft?.id === medication.id && draft.field === field;
            return (
              <div key={field} className={active ? "field-row active" : "field-row"}>
                <div className="field-label">{FIELD_LABELS[field]}</div>
                <div className="value-line">
                  {editing ? (
                    <div className="draft">
                      <input
                        aria-label={`Edit ${FIELD_LABELS[field]}`}
                        value={draft.value}
                        onChange={(event) => setDraft({ ...draft, value: event.target.value })}
                      />
                      <button
                        type="button"
                        className="mini primary"
                        disabled={busy}
                        onClick={() =>
                          run(async () => {
                            await onDecide(medication.id, field, "edit", draft.value);
                            setDraft(null);
                          })
                        }
                      >
                        Save
                      </button>
                      <button type="button" className="mini" onClick={() => setDraft(null)}>
                        Cancel
                      </button>
                    </div>
                  ) : (
                    <button type="button" className="text-btn" onClick={() => onFocus(medication, field)}>
                      {displayValue(cell.raw, cell.normalized)}
                    </button>
                  )}
                  {cell.page ? (
                    <button type="button" className="page-chip" onClick={() => onFocus(medication, field)}>
                      p.{cell.page}
                    </button>
                  ) : null}
                  <span className={statusClass(cell.human_status)}>{cell.human_status}</span>
                  {cell.reasons.length > 0 ? <div className="reasons">{cell.reasons.join("; ")}</div> : null}
                  {editing || !canReview ? null : (
                  <div className="actions">
                    <button
                      type="button"
                      className="mini"
                      disabled={busy}
                      onClick={() =>
                        setDraft({
                          id: medication.id,
                          field,
                          value: cell.normalized || cell.raw || "",
                        })
                      }
                    >
                      Edit
                    </button>
                    <button
                      type="button"
                      className="mini"
                      disabled={busy}
                      onClick={() => run(() => onDecide(medication.id, field, "approve"))}
                    >
                      Approve
                    </button>
                    <button
                      type="button"
                      className="mini"
                      disabled={busy}
                      onClick={() => run(() => onDecide(medication.id, field, "reject"))}
                    >
                      Reject
                    </button>
                  </div>
                  )}
                </div>
              </div>
            );
          })}
        </article>
      ))}

      <div className="audit">
        <div className="med-head">
          <h3>Audit log</h3>
          {canReview ? (
            <button type="button" className="mini" disabled={busy} onClick={() => run(onReset)}>
              Reset edits
            </button>
          ) : null}
        </div>
        {detail.audit.length === 0 ? (
          <p className="empty">No corrections yet. Edits, approvals, and rejections are logged with the reviewer name and the time.</p>
        ) : (
          <ul>
            {detail.audit.slice().reverse().map((event) => (
              <li key={event.id}>{formatAudit(event)}</li>
            ))}
          </ul>
        )}
      </div>
    </aside>
  );
}

// Three states: waiting for a person, cleared by a person, or never flagged.
function reviewPill(medication: Medication): { className: string; label: string } {
  if (medication.review_required) return { className: "pill warn", label: "Needs review" };
  if (medication.validation_status === "needs_review") return { className: "pill edit", label: "Reviewed" };
  return { className: "pill ok", label: "Machine-accepted" };
}

function statusClass(status: string): string {
  if (status === "approved") return "pill ok";
  if (status === "rejected") return "pill bad";
  if (status === "edited") return "pill edit";
  return "pill";
}

function formatAudit(event: AuditEvent): string {
  const when = event.ts.replace("T", " ").replace("+00:00", " UTC");
  if (event.action === "reset") return `${when} · ${event.reviewer} reset local edits`;
  if (event.action === "route") return `${when} · ${event.reviewer} routed the case (${event.new_value})`;
  const target = [event.medication_id, event.field].filter(Boolean).join(" · ");
  const change =
    event.action === "edit"
      ? `changed ${event.old_value || "empty"} to ${event.new_value || "empty"}`
      : event.action;
  return `${when} · ${event.reviewer} ${change}${target ? ` (${target})` : ""}`;
}
