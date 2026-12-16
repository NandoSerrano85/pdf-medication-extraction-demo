import { useEffect, useState } from "react";
import { previewValue } from "../api";
import {
  FIELD_LABELS,
  fieldText,
  formatTokens,
  formatUsd,
  formatWhen,
  previewLine,
  sentence,
} from "../lib/format";
import {
  attentionFirst,
  confirmable,
  flaggedFields,
  medState,
  pendingFields,
  undoable,
} from "../lib/review";
import type {
  AuditEvent,
  CaseDetail,
  CaseSummary,
  Decision,
  DecisionAction,
  Evidence,
  FieldKey,
  FieldValue,
  Medication,
} from "../types";
import { FIELD_KEYS } from "../types";
import { Findings } from "./Findings";

interface Props {
  detail: CaseDetail;
  selectedId: string | null;
  selectedField: FieldKey | null;
  // The next packet that still needs work, if there is one.
  next: CaseSummary | null;
  // False for a role that may read but not change values.
  canReview: boolean;
  // A medication to open and scroll to when the column appears. Set when a
  // held-back item is followed here from the Insurance and pharmacy screen.
  revealId: string | null;
  onRevealed: () => void;
  onFocus: (medication: Medication, field: FieldKey, scroll?: boolean) => void;
  onEvidence: (evidence: Evidence) => void;
  onDecide: (
    medicationId: string,
    field: FieldKey,
    action: DecisionAction,
    value?: string,
  ) => Promise<void>;
  onDecideMany: (decisions: Decision[]) => Promise<void>;
  onNext: () => void;
  onReset: () => Promise<void>;
}

export function ReviewColumn({
  detail,
  selectedId,
  selectedField,
  next,
  canReview,
  revealId,
  onRevealed,
  onFocus,
  onEvidence,
  onDecide,
  onDecideMany,
  onNext,
  onReset,
}: Props) {
  const { extraction } = detail;
  const usage = extraction.usage;
  const medications = attentionFirst(extraction.medications);
  const [draft, setDraft] = useState<{ id: string; field: FieldKey; value: string } | null>(null);
  // What the server would save for the text being typed.
  const [preview, setPreview] = useState<{ value: string; normalized: string | null } | null>(null);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const [confirmReset, setConfirmReset] = useState(false);
  // Flagged medications start open. Clean ones stay on one line until asked.
  const [open, setOpen] = useState<Set<string>>(
    () =>
      new Set(
        extraction.medications
          .filter((item) => item.validation_status === "needs_review" || item.id === revealId)
          .map((item) => item.id),
      ),
  );

  useEffect(() => {
    if (!revealId) return;
    const row =
      document.querySelector<HTMLElement>(".review .field-row.active") ||
      document.querySelector<HTMLElement>(".review .med-card.selected");
    row?.scrollIntoView({ block: "center" });
    // Keyboard and screen-reader users land on the value, not the top of the page.
    row?.querySelector<HTMLElement>("button")?.focus({ preventScroll: true });
    onRevealed();
    // Runs once, when the column appears.
  }, []);

  // Ask the server how the typed text would be saved, a moment after the
  // typing stops. The save uses the same function, so the two cannot disagree.
  // Each keystroke cancels the request before it, and previewLine only shows
  // an answer that is for the text in the box, so an old answer never shows.
  const draftField = draft?.field;
  const draftValue = draft?.value.trim() || "";
  useEffect(() => {
    if (!draftField || !draftValue) {
      setPreview(null);
      return;
    }
    const control = new AbortController();
    const timer = window.setTimeout(() => {
      previewValue(draftField, draftValue, control.signal)
        .then((normalized) => {
          if (!control.signal.aborted) setPreview({ value: draftValue, normalized });
        })
        .catch(() => {
          if (!control.signal.aborted) setPreview(null);
        });
    }, 150);
    return () => {
      control.abort();
      window.clearTimeout(timer);
    };
  }, [draftField, draftValue]);

  const flagged = medications.reduce((sum, item) => sum + flaggedFields(item).length, 0);
  const ruleFlags = detail.findings.flag_count;
  const waiting = medications.reduce((sum, item) => sum + pendingFields(item).length, 0);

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

  function toggle(id: string) {
    setOpen((current) => {
      const copy = new Set(current);
      if (copy.has(id)) copy.delete(id);
      else copy.add(id);
      return copy;
    });
  }

  function startEdit(medication: Medication, field: FieldKey) {
    const cell = medication[field];
    onFocus(medication, field, false);
    setDraft({ id: medication.id, field, value: fieldText(field, cell.raw, cell.normalized) });
  }

  function saveDraft() {
    if (!draft || busy) return;
    const current = draft;
    void run(async () => {
      await onDecide(current.id, current.field, "edit", current.value);
      setDraft(null);
    });
  }

  return (
    <aside className="review">
      {failure ? <div className="banner bad">Not saved: {failure}</div> : null}

      <section
        className={flagged > 0 ? "todo attention" : waiting === 0 ? "todo finished" : "todo"}
        aria-live="polite"
      >
        {!canReview ? (
          <>
            <h3>You can read this packet</h3>
            <p>
              {flagged > 0
                ? `${flagged} ${flagged === 1 ? "value is" : "values are"} waiting for a clinical reviewer. They are listed first.`
                : waiting > 0
                  ? "Nothing is flagged. A clinical reviewer has not confirmed it yet."
                  : "A clinical reviewer has confirmed every value."}{" "}
              Your role cannot change values.
            </p>
          </>
        ) : flagged > 0 ? (
          <>
            <h3>
              {flagged} {flagged === 1 ? "value needs" : "values need"} your attention
            </h3>
            <p>
              {flagged === 1 ? "It is" : "They are"} listed first. Fill {flagged === 1 ? "it" : "them"} in
              or say {flagged === 1 ? "it is" : "they are"} not in the document. Then you can confirm
              the rest in one click.
            </p>
          </>
        ) : waiting > 0 ? (
          <>
            <h3>{ruleFlags > 0 ? "No values are flagged" : "Nothing is flagged"}</h3>
            <p>
              {ruleFlags > 0
                ? `Read the ${ruleFlags === 1 ? "rule flag" : `${ruleFlags} rule flags`} below first. `
                : ""}
              Check the medications against the page. If they look right, confirm them all.
            </p>
            <button
              type="button"
              className="btn primary big"
              disabled={busy}
              onClick={() =>
                run(async () => {
                  await onDecideMany(confirmable(medications));
                  if (next) onNext();
                })
              }
            >
              {next ? "Confirm all and open the next packet" : "Confirm all"}
            </button>
          </>
        ) : (
          <>
            <h3 className="done">✓ This packet is finished</h3>
            {next ? (
              <button type="button" className="btn primary big" onClick={onNext}>
                Open the next packet
              </button>
            ) : (
              <p>Every packet is finished. Nothing else needs you.</p>
            )}
          </>
        )}
      </section>

      {detail.route.status === "clinical_review" ? (
        <div className="banner">
          Sent to clinical review by {detail.route.by}
          {detail.route.note ? `: ${detail.route.note}` : "."}
        </div>
      ) : null}
      <Findings findings={detail.findings} onEvidence={onEvidence} />

      {medications.map((medication) => {
        const state = medState(medication);
        const isOpen = open.has(medication.id);
        const toConfirm = confirmable([medication]);
        const toUndo = undoable(medication);
        const name = fieldText(
          "medication_name",
          medication.medication_name.raw,
          medication.medication_name.normalized,
        );
        const brief = [medication.dose, medication.frequency]
          .map((cell) => cell.normalized || cell.raw)
          .filter(Boolean)
          .join(" · ");
        return (
          <article
            key={medication.id}
            className={[
              "med-card",
              medication.id === selectedId ? "selected" : "",
              state === "attention" ? "attention" : "",
            ].join(" ")}
          >
            <div className="med-head">
              <button
                type="button"
                className="med-summary"
                title="Show this medication on the page"
                onClick={() => onFocus(medication, "medication_name")}
              >
                <strong>{name || "Unnamed medication"}</strong>
                {brief ? <span>{brief}</span> : null}
              </button>
              <span className={STATE_PILL[state].className}>{STATE_PILL[state].label}</span>
            </div>
            <div className="med-actions">
              {canReview && toConfirm.length > 0 ? (
                <button
                  type="button"
                  className="btn primary"
                  disabled={busy}
                  onClick={() => run(() => onDecideMany(toConfirm))}
                >
                  {state === "attention" ? "Confirm the other values" : "Confirm"}
                </button>
              ) : null}
              {canReview && state === "confirmed" && toUndo.length > 0 ? (
                <button
                  type="button"
                  className="btn quiet"
                  disabled={busy}
                  onClick={() => run(() => onDecideMany(toUndo))}
                >
                  Undo
                </button>
              ) : null}
              <button
                type="button"
                className="btn quiet"
                aria-expanded={isOpen}
                onClick={() => toggle(medication.id)}
              >
                {isOpen ? "Hide details" : "Show details"}
              </button>
            </div>
            {isOpen
              ? FIELD_KEYS.map((field) => {
                  const cell = medication[field];
                  const active = medication.id === selectedId && field === selectedField;
                  const editing = draft?.id === medication.id && draft.field === field;
                  const text = fieldText(field, cell.raw, cell.normalized);
                  const label = FIELD_LABELS[field];
                  const decided = cell.human_status !== "pending";
                  return (
                    <div
                      key={field}
                      className={[
                        "field-row",
                        active ? "active" : "",
                        cell.review_required ? "flagged" : "",
                      ].join(" ")}
                    >
                      <div className="field-label">{label}</div>
                      <div className="value-line">
                        {editing ? (
                          <div className="draft">
                            <input
                              autoFocus
                              aria-label={`${label} for ${name}`}
                              aria-describedby="draft-hint"
                              value={draft.value}
                              onChange={(event) => setDraft({ ...draft, value: event.target.value })}
                              onKeyDown={(event) => {
                                if (event.key === "Enter") saveDraft();
                                if (event.key === "Escape") setDraft(null);
                              }}
                            />
                            <button type="button" className="btn primary" disabled={busy} onClick={saveDraft}>
                              Save
                            </button>
                            <button type="button" className="btn" onClick={() => setDraft(null)}>
                              Cancel
                            </button>
                            <span className="hint" id="draft-hint">
                              <span aria-live="polite">{previewLine(field, draft.value, preview)}</span>
                              {field === "start_date"
                                ? "Write the month first, like 3/14/2024 or March 14, 2024. "
                                : ""}
                              Press Enter to save or Esc to cancel.
                            </span>
                          </div>
                        ) : (
                          <>
                            <button
                              type="button"
                              className={text ? "text-btn" : "text-btn missing"}
                              title="Show on the page"
                              onClick={() => onFocus(medication, field)}
                            >
                              {text || (cell.human_status === "approved" ? "Not in the document" : "Not found")}
                            </button>
                            {cell.page ? (
                              <button
                                type="button"
                                className="page-chip"
                                title="Show on the page"
                                onClick={() => onFocus(medication, field)}
                              >
                                Page {cell.page}
                              </button>
                            ) : null}
                            {decided ? (
                              <span className={STATUS_PILL[cell.human_status].className}>
                                {STATUS_PILL[cell.human_status].label}
                              </span>
                            ) : null}
                          </>
                        )}
                        {cell.review_required && cell.reasons.length > 0 ? (
                          <div className="reasons">{cell.reasons.map(sentence).join(" ")}</div>
                        ) : null}
                        {editing || !canReview ? null : (
                          <div className="actions">
                            {fieldActions(cell).map((item) => (
                              <button
                                key={item.label}
                                type="button"
                                className={item.primary ? "btn primary" : "btn"}
                                disabled={busy}
                                onClick={() =>
                                  item.action === "edit"
                                    ? startEdit(medication, field)
                                    : run(() => onDecide(medication.id, field, item.action))
                                }
                              >
                                {item.label}
                              </button>
                            ))}
                          </div>
                        )}
                      </div>
                    </div>
                  );
                })
              : null}
          </article>
        );
      })}

      <details className="cost">
        <summary>
          Processing cost for this packet: <strong>{formatUsd(usage.estimated_cost_usd)}</strong>
          {usage.hypothetical ? " (estimate, no AI service was used)" : " (estimate)"}
        </summary>
        <dl>
          <div>
            <dt>Priced as</dt>
            <dd>{usage.priced_model}</dd>
          </div>
          <div>
            <dt>Text read and written</dt>
            <dd>
              {formatTokens(usage.input_tokens)} tokens in, {formatTokens(usage.output_tokens)} out
            </dd>
          </div>
        </dl>
        <p>
          {usage.hypothetical
            ? `This packet was read by the built-in offline extractor (${usage.model}), so nothing was charged. The amount is what ${usage.priced_model} would cost at its published list price, from an estimated token count. It is not an invoice.`
            : `Token counts are from the provider. The amount is a list-price estimate for ${usage.model}, not an invoice.`}
        </p>
      </details>

      <div className="audit">
        <div className="med-head">
          <h3>Change history</h3>
          {confirmReset || !canReview ? null : (
            <button
              type="button"
              className="btn quiet"
              disabled={busy || detail.audit.length === 0}
              onClick={() => setConfirmReset(true)}
            >
              Start over
            </button>
          )}
        </div>
        {confirmReset ? (
          <div className="banner confirm" role="alertdialog" aria-label="Start over">
            <p>
              Erase every change you made to this packet? The history below is kept, but your
              confirmations and corrections are removed.
            </p>
            <div className="actions">
              <button
                type="button"
                className="btn danger"
                disabled={busy}
                onClick={() =>
                  run(async () => {
                    await onReset();
                    setConfirmReset(false);
                  })
                }
              >
                Yes, start over
              </button>
              <button type="button" className="btn" onClick={() => setConfirmReset(false)}>
                Keep my work
              </button>
            </div>
          </div>
        ) : null}
        {detail.audit.length === 0 ? (
          <p className="empty">
            Nothing yet. Every confirmation and correction is recorded here with your name and the
            time.
          </p>
        ) : (
          <ul>
            {detail.audit
              .slice()
              .reverse()
              .map((event) => (
                <li key={event.id}>{formatAudit(event, extraction.medications)}</li>
              ))}
          </ul>
        )}
      </div>
    </aside>
  );
}

const STATE_PILL = {
  attention: { className: "pill warn", label: "Needs your attention" },
  confirmed: { className: "pill ok", label: "✓ Confirmed" },
  clean: { className: "pill", label: "No issues found" },
};

const STATUS_PILL = {
  pending: { className: "pill", label: "" },
  approved: { className: "pill ok", label: "✓ Confirmed" },
  edited: { className: "pill edit", label: "Changed by you" },
  rejected: { className: "pill bad", label: "Marked wrong" },
};

interface FieldAction {
  label: string;
  action: DecisionAction;
  primary?: boolean;
}

// The fewest buttons that fit the state of one value. A clean value is
// confirmed from the medication's own Confirm button, not one at a time.
function fieldActions(cell: FieldValue): FieldAction[] {
  if (cell.human_status !== "pending") {
    return [
      { label: "Undo", action: "undo" },
      { label: "Change", action: "edit" },
    ];
  }
  if (!(cell.normalized || cell.raw)) {
    return [
      { label: "Type it in", action: "edit", primary: true },
      { label: "Not in the document", action: "approve" },
    ];
  }
  if (cell.review_required) {
    return [
      { label: "This is correct", action: "approve", primary: true },
      { label: "Change", action: "edit" },
      { label: "Mark wrong", action: "reject" },
    ];
  }
  return [
    { label: "Change", action: "edit" },
    { label: "Mark wrong", action: "reject" },
  ];
}

function formatAudit(event: AuditEvent, medications: Medication[]): string {
  const who = `${formatWhen(event.ts)} · ${event.reviewer}`;
  if (event.action === "reset") return `${who} started over`;
  if (event.action === "route") return `${who} routed the packet (${event.new_value || "no status"})`;
  const medication = medications.find((item) => item.id === event.medication_id);
  const name = medication
    ? fieldText("medication_name", medication.medication_name.raw, medication.medication_name.normalized) ||
      "a medication"
    : "a medication";
  const label = (event.field && FIELD_LABELS[event.field]) || "value";
  const target = event.field === "medication_name" ? `the name of ${name}` : `the ${label.toLowerCase()} of ${name}`;
  const show = (value: string | null) =>
    value ? `“${fieldText(event.field || "", value, null)}”` : "empty";
  if (event.action === "edit") {
    return `${who} changed ${target} from ${show(event.old_value)} to ${show(event.new_value)}`;
  }
  if (event.action === "approve") {
    return event.old_value
      ? `${who} confirmed ${target} (${show(event.old_value)})`
      : `${who} confirmed ${target} is not in the document`;
  }
  if (event.action === "reject") return `${who} marked ${target} wrong (${show(event.old_value)})`;
  if (event.action === "undo") return `${who} undid their decision on ${target}`;
  return `${who} ${event.action} ${target}`;
}
