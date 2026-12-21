import { Fragment, useEffect, useRef, useState, type ReactNode } from "react";
import {
  FIELD_LABELS,
  fieldText,
  formatTokens,
  formatUsd,
  previewLine,
  sentence,
} from "../lib/format";
import { previewValue } from "../api";
import {
  attentionFirst,
  attentionHeadline,
  confirmable,
  confirmLabel,
  flaggedFields,
  flaggedFirst,
  pagesOf,
  quietFields,
  medState,
  pendingFields,
  undoable,
} from "../lib/review";
import { useNarrow } from "../lib/narrow";
import { placeWarnings } from "../lib/warnings";
import { MedicationWarnings, SharedWarningsCard } from "./Warnings";
import type {
  CaseDetail,
  CaseSummary,
  Decision,
  DecisionAction,
  Evidence,
  FieldKey,
  FieldValue,
  Medication,
} from "../types";
import { ChangeLogButton, ChangeLogList, ValueSignature } from "./ChangeLog";
import { Findings } from "./Findings";
import { showSection } from "./Fold";
import { History } from "./History";
import { OrderDetailRow } from "./OrderDetailRow";
import { Opioids } from "./Opioids";
import { NameCheckBox } from "./NameCheckBox";
import { hasFindings, Packet } from "./Packet";
import { RecordLinks } from "./RecordLinks";
import type { OnClear } from "./CheckButton";
import { PrescriberAnswer, type OnPrescription } from "./PrescriberAnswer";
import { SignOff } from "./SignOff";
import { PriorAuth, type OnPriorAuth } from "./PriorAuth";
import { WriteOrder, type OnWriteOrder } from "./WriteOrder";
import { formatWhen } from "../lib/format";

interface Props {
  detail: CaseDetail;
  selectedId: string | null;
  selectedField: FieldKey | null;
  // The next packet that still needs work, if there is one.
  next: CaseSummary | null;
  // False for a role that may read but not change values.
  canReview: boolean;
  onFocus: (medication: Medication, field: FieldKey, scroll?: boolean) => void;
  onEvidence: (evidence: Evidence) => void;
  onDecide: (
    medicationId: string,
    field: FieldKey,
    action: DecisionAction,
    value?: string,
  ) => Promise<void>;
  onDecideMany: (decisions: Decision[]) => Promise<void>;
  onHistoryCheck: (key: string, action: "confirm" | "reopen") => Promise<void>;
  // The next three are given to a doctor only.
  onClear?: OnClear;
  onSignOff?: (action: "sign" | "withdraw", note?: string) => Promise<void>;
  onPrescription?: OnPrescription;
  // Writing a new order and removing one written in the app: a doctor only.
  onWriteOrder?: OnWriteOrder;
  onCancelOrder?: (medicationId: string, reason: string) => Promise<void>;
  // Preparing a prior authorization request: a nurse or a doctor.
  onPriorAuth?: OnPriorAuth;
  onNext: () => void;
  onReset: () => Promise<void>;
  // The buttons that switch this column between screens.
  tabs?: ReactNode;
}

export function ReviewColumn({
  detail,
  selectedId,
  selectedField,
  next,
  canReview,
  onFocus,
  onEvidence,
  onDecide,
  onDecideMany,
  onHistoryCheck,
  onClear,
  onSignOff,
  onPrescription,
  onWriteOrder,
  onCancelOrder,
  onPriorAuth,
  onNext,
  onReset,
  tabs,
}: Props) {
  // Orders a doctor typed in the app. They were not read from a page, so
  // they come after the medications that were, under their own heading.
  const written = new Map((detail.orders?.items ?? []).map((item) => [item.medication_id, item]));
  const requests = new Map((detail.prior_auth?.items ?? []).map((item) => [item.medication_id, item]));
  const [removing, setRemoving] = useState<{ id: string; reason: string } | null>(null);
  const answers = new Map(detail.prescriptions.map((item) => [item.medication_id, item]));
  const { extraction } = detail;
  const nameChecks = new Map(detail.name_guard.checks.map((check) => [check.medication_id, check]));
  const usage = extraction.usage;
  const narrow = useNarrow();
  const medications = [
    ...attentionFirst(extraction.medications.filter((item) => !written.has(item.id))),
    ...extraction.medications.filter((item) => written.has(item.id)),
  ];
  const readCount = medications.length - written.size;
  const firstWritten = written.size > 0 ? readCount : -1;
  // Each warning has one place: the card of the medication it is about, or
  // one shared card when it is about several.
  const placed = placeWarnings(detail, medications);
  // Cards that showed a waiting warning since this packet was opened.
  const hadWarnings = useRef<Set<string>>(new Set());
  const openWarnings =
    placed.shared.open + [...placed.byMedication.values()].reduce((sum, item) => sum + item.open, 0);
  const [draft, setDraft] = useState<{ id: string; field: FieldKey; value: string } | null>(null);
  // What the server would save for the text being typed.
  const [preview, setPreview] = useState<{ value: string; normalized: string | null } | null>(null);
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
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const [confirmReset, setConfirmReset] = useState(false);
  // Medications with a flagged value start open. The rest stay on one line until asked.
  const [open, setOpen] = useState<Set<string>>(
    () =>
      new Set(
        extraction.medications
          // Only while a flagged value still waits. One a person has settled
          // is back to one line the next time the packet is opened.
          .filter((item) => flaggedFields(item).length > 0)
          .map((item) => item.id),
      ),
  );

  const flagged = medications.reduce((sum, item) => sum + flaggedFields(item).length, 0);
  const flaggedMeds = medications.filter((item) => flaggedFields(item).length > 0).length;
  // Medications with a flagged value, then the ones that only need a look.
  const firstClean = medications.findIndex(
    (item) => item.validation_status !== "needs_review" && !written.has(item.id),
  );
  const cleanLeft = medications.filter(
    (item) => item.validation_status !== "needs_review" && pendingFields(item).length > 0,
  ).length;
  const ruleFlags = detail.findings.flag_count;
  const waiting = medications.reduce((sum, item) => sum + pendingFields(item).length, 0);

  // The read-only context under the medications, as buttons that jump to it.
  // One is marked when something in it is waiting for a person.
  const sections = [
    hasFindings(detail.packet)
      ? { id: "section-packet", label: "Packet check", open: detail.packet.attention > 0 }
      : null,
    // The warnings from these three are on the cards above. The sections
    // themselves are the full detail behind them.
    { id: "section-rules", label: "Written rules", open: false },
    detail.opioids.applies ? { id: "section-opioids", label: "Opioid arithmetic", open: false } : null,
    detail.history.drugs.length > 0
      ? { id: "section-history", label: "Whole history", open: placed.historyElsewhere > 0 }
      : null,
    { id: "section-signoff", label: "Doctor's sign-off", open: false },
  ].filter((item) => item !== null);

  // A button that was pressed is often gone once its work is done (Confirm
  // becomes Undo). Without this the keyboard falls back to the top of the
  // page. Focus stays on the same row, or else the same medication.
  function keepFocusNear(from: HTMLElement | null) {
    if (!from) return;
    const anchors = ["[data-row]", ".med-actions", ".med-card", ".todo"]
      .map((selector) => from.closest<HTMLElement>(selector))
      .filter((item): item is HTMLElement => item !== null);
    requestAnimationFrame(() =>
      requestAnimationFrame(() => {
        if (document.activeElement && document.activeElement !== document.body) return;
        if (from.isConnected && !(from as HTMLButtonElement).disabled) {
          from.focus();
          return;
        }
        for (const anchor of anchors) {
          const next = anchor.isConnected
            ? anchor.querySelector<HTMLElement>("button:not([disabled])")
            : null;
          if (next) {
            next.focus();
            return;
          }
        }
      }),
    );
  }

  async function run(task: () => Promise<void>) {
    const from = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    setBusy(true);
    setFailure(null);
    try {
      await task();
    } catch (err) {
      setFailure(err instanceof Error ? err.message : "The change was not saved.");
    } finally {
      setBusy(false);
      keepFocusNear(from);
    }
  }

  // Medications whose values with no issue are shown one per row, with their
  // buttons, because someone chose "Change a value".
  const [spreadOut, setSpreadOut] = useState<Set<string>>(new Set());
  function spread(id: string, on: boolean) {
    setSpreadOut((current) => {
      const copy = new Set(current);
      if (on) copy.add(id);
      else copy.delete(id);
      return copy;
    });
    // The pressed button is gone. Focus moves to the first value it opened,
    // or back to the button that opens them.
    requestAnimationFrame(() => {
      const card = document.querySelector(`[data-med="${CSS.escape(id)}"]`);
      const target = on
        ? card?.querySelector<HTMLElement>(".field-row:not(.flagged) .actions button")
        : card?.querySelector<HTMLElement>(".quiet-values .btn.quiet");
      target?.focus();
    });
  }

  function toggle(id: string) {
    setOpen((current) => {
      const copy = new Set(current);
      if (copy.has(id)) copy.delete(id);
      else copy.add(id);
      return copy;
    });
  }

  // When the edit box closes (saved, cancelled or Esc), the keyboard goes
  // back to the Change button it came from, not to the top of the page.
  const lastEdited = useRef<string | null>(null);
  useEffect(() => {
    if (draft) {
      lastEdited.current = `${draft.id}:${draft.field}`;
      return;
    }
    const key = lastEdited.current;
    lastEdited.current = null;
    if (!key) return;
    const row = document.querySelector(`[data-row="${CSS.escape(key)}"]`);
    const buttons = Array.from(row?.querySelectorAll("button") ?? []);
    (buttons.find((item) => item.textContent?.trim() === "Change") ?? buttons[0])?.focus();
  }, [draft]);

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

  // Warnings about several medications come after the medications with a
  // flagged value, so the values to check stay first, and before the ones
  // with no issue.
  const sharedCard = (
    <SharedWarningsCard
      shared={placed.shared}
      opioids={detail.opioids}
      onEvidence={onEvidence}
      onCheck={canReview ? onHistoryCheck : undefined}
      onClear={onClear}
    />
  );

  // Buttons that jump to the detail sections. On a phone they sit with those
  // sections, below the medications, so the first medication is higher up.
  const jumpRow = (
    <nav className="jump-row" aria-label="Also on this packet">
      {sections.map((item) => (
        <button
          key={item.id}
          type="button"
          className={item.open ? "jump warn" : "jump"}
          onClick={() => showSection(item.id)}
        >
          {item.label}
        </button>
      ))}
      <ChangeLogButton
        audit={detail.audit}
        signatures={detail.signatures}
        medications={extraction.medications}
      />
    </nav>
  );

  return (
    <aside className="review">
      {tabs}
      {failure ? <div className="banner bad" role="alert">Not saved: {failure}</div> : null}

      <section className="todo" aria-live="polite">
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
            <h3>{attentionHeadline(flaggedMeds, flagged).title}</h3>
            <p>
              <strong>{attentionHeadline(flaggedMeds, flagged).values}</strong>, right below. Fill{" "}
              {flagged === 1 ? "it" : "each one"} in, or say it is not in the document.
            </p>
          </>
        ) : waiting > 0 ? (
          <>
            <h3>{ruleFlags > 0 ? "No values are flagged" : "Nothing is flagged"}</h3>
            <p>
              {ruleFlags > 0
                ? "Read the warnings on the medications below first. "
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
        {openWarnings > 0 ? (
          <p className="warnings-line">
            {openWarnings === 1 ? "1 warning" : `${openWarnings} warnings`} to check, shown with the
            medications {openWarnings === 1 ? "it is" : "they are"} about.
          </p>
        ) : null}
      </section>

      {narrow ? null : jumpRow}

      {onWriteOrder ? (
        <WriteOrder
          onWrite={async (draft, confirm) => {
            const result = await onWriteOrder(draft, confirm);
            return result;
          }}
        />
      ) : null}

      {detail.route.status === "clinical_review" ? (
        <div className="banner">
          Sent to clinical review by {detail.route.by}
          {detail.route.note ? `: ${detail.route.note}` : "."}
        </div>
      ) : null}
      {medications.map((medication, index) => {
        const state = medState(medication);
        const isOpen = open.has(medication.id);
        const toConfirm = confirmable([medication]);
        const order = written.get(medication.id);
        // A written order has no reading to go back to.
        const toUndo = order ? [] : undoable(medication);
        const name = fieldText(
          "medication_name",
          medication.medication_name.raw,
          medication.medication_name.normalized,
        );
        const brief = [medication.dose, medication.frequency]
          .map((cell) => cell.normalized || cell.raw)
          .filter(Boolean)
          .join(" · ");
        const confirm = confirmLabel(medication, FIELD_LABELS);
        // Values with no issue share one line until someone asks to change one.
        const quiet = spreadOut.has(medication.id) ? [] : quietFields(medication);
        const ownWarnings = placed.byMedication.get(medication.id)?.open ?? 0;
        const pill =
          state !== "attention" && ownWarnings > 0
            ? WARNING_PILL
            : order
              ? WRITTEN_PILL
              : STATE_PILL[state];
        if (ownWarnings > 0) hadWarnings.current.add(medication.id);
        return (
          <Fragment key={medication.id}>
          {index === Math.max(firstClean, 0) && firstClean !== -1 ? sharedCard : null}
          {index === firstClean && firstClean > 0 ? (
            <h4 className="group-head">
              {cleanLeft > 0 ? `No issues found (${readCount - firstClean})` : `The rest (${readCount - firstClean})`}
            </h4>
          ) : null}
          {index === firstWritten ? (
            <h4 className="group-head">Written in the app ({written.size})</h4>
          ) : null}
          <article
            data-med={medication.id}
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
                {/* An open card lists dose and frequency below, so they are not said twice. */}
                {brief && !isOpen ? <span>{brief}</span> : null}
              </button>
              <span className={pill.className} tabIndex={0}
                data-tip={pill.tip}
                aria-description={pill.tip}
              >
                {pill.label}
              </span>
            </div>
            <div className="med-actions">
              {canReview && toConfirm.length > 0 ? (
                <button
                  type="button"
                  className="btn primary"
                  disabled={busy}
                  title={confirm.hint}
                  onClick={() => run(() => onDecideMany(toConfirm))}
                >
                  {confirm.label}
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
            {order ? (
              <p className="event-meta written-line">
                Written in the app by {order.by_name || order.by}, {formatWhen(order.at)}. Not
                read from a page.
              </p>
            ) : (
              <PrescriberAnswer answer={answers.get(medication.id)} onAnswer={onPrescription} />
            )}
            {isOpen
              ? flaggedFirst(medication).filter((field) => !quiet.includes(field)).map((field) => {
                  const cell = medication[field];
                  const active = medication.id === selectedId && field === selectedField;
                  const editing = draft?.id === medication.id && draft.field === field;
                  const text = fieldText(field, cell.raw, cell.normalized);
                  const label = FIELD_LABELS[field];
                  const decided = cell.human_status !== "pending";
                  return (
                    <div
                      key={field}
                      data-row={`${medication.id}:${field}`}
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
                            <span className="hint">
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
                            {decided && !order ? (
                              <span className={STATUS_PILL[cell.human_status].className}>
                                {STATUS_PILL[cell.human_status].label}
                              </span>
                            ) : null}
                          </>
                        )}
                        {cell.review_required && cell.reasons.length > 0 ? (
                          <div className="reasons">{cell.reasons.map(sentence).join(" ")}</div>
                        ) : null}
                        {field === "medication_name" && nameChecks.has(medication.id) && !editing ? (
                          <NameCheckBox
                            check={nameChecks.get(medication.id)!}
                            canReview={canReview}
                            busy={busy}
                            onUse={(name) =>
                              run(() => onDecide(medication.id, "medication_name", "edit", name))
                            }
                          />
                        ) : null}
                        {editing ? null : (
                          <ValueSignature audit={detail.audit} medication={medication} field={field} />
                        )}
                        {editing ||
                        !canReview ||
                        // A written order is changed by a doctor only, and
                        // its prescriber is whoever wrote it.
                        (order && (!onWriteOrder || field === "prescriber")) ? null : (
                          <div className="actions">
                            {(order ? CHANGE_ONLY : fieldActions(cell)).map((item) => (
                              <button
                                key={item.label}
                                type="button"
                                className={
                                  item.primary ? "btn primary" : item.action === "reject" ? "btn wrong" : "btn"
                                }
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
            {isOpen && quiet.length > 0 ? (
              <div className="quiet-values">
                <dl>
                  {quiet.map((field) => (
                    <div key={field} data-row={`${medication.id}:${field}`}>
                      <dt>{FIELD_LABELS[field]}</dt>
                      <dd>
                        <button
                          type="button"
                          className={medication.id === selectedId && field === selectedField ? "active" : ""}
                          title="Show on the page"
                          onClick={() => onFocus(medication, field)}
                        >
                          {fieldText(field, medication[field].raw, medication[field].normalized)}
                        </button>
                      </dd>
                    </div>
                  ))}
                </dl>
                <p>
                  <span>No issues found.</span>
                  {pagesOf(medication, quiet).map((item) => (
                    <button
                      key={item.page}
                      type="button"
                      className="page-chip"
                      title="Show on the page"
                      onClick={() => onFocus(medication, item.field)}
                    >
                      Page {item.page}
                    </button>
                  ))}
                  {canReview ? (
                    <button type="button" className="btn quiet" onClick={() => spread(medication.id, true)}>
                      Change a value
                    </button>
                  ) : null}
                </p>
              </div>
            ) : null}
            {isOpen && spreadOut.has(medication.id) && quietFields(medication).length > 0 ? (
              <p className="quiet-fold">
                <button type="button" className="btn quiet" onClick={() => spread(medication.id, false)}>
                  Fold values back
                </button>
              </p>
            ) : null}
            {/* A warning that waits for a person shows, under the values, whether or not the
                card is open. Once checked it stays where it was, with its
                Undo, until the packet is opened again. */}
            {isOpen || ownWarnings > 0 || hadWarnings.current.has(medication.id) ? (
              <MedicationWarnings
                warnings={placed.byMedication.get(medication.id)}
                opioids={detail.opioids}
                onEvidence={onEvidence}
                onCheck={canReview ? onHistoryCheck : undefined}
                onClear={onClear}
              />
            ) : null}
            <PriorAuth
              item={requests.get(medication.id)}
              caseId={extraction.case_id}
              missing={detail.prior_auth?.missing ?? []}
              note={detail.prior_auth?.note ?? ""}
              cardOpen={isOpen}
              onPriorAuth={onPriorAuth}
              sending={detail.outbound?.destinations.some(
                (item) => item.id === "insurance" && item.on,
              )}
            />
            {isOpen && order && onCancelOrder && removing?.id !== medication.id ? (
              <p className="remove-order">
                <button
                  type="button"
                  className="btn danger-outline"
                  disabled={busy}
                  onClick={() => setRemoving({ id: medication.id, reason: "" })}
                >
                  Remove this order
                </button>
              </p>
            ) : null}
            {order && onCancelOrder && removing?.id === medication.id ? (
              <div className="banner confirm" role="alertdialog" aria-label="Remove this order">
                <p>
                  Remove the order for {name} from this packet? Any prior authorization request
                  for it goes too. The change log keeps the order and who removed it.
                </p>
                <label className="named-field">
                  <span>Why it is removed (optional)</span>
                  <input
                    autoFocus
                    maxLength={500}
                    value={removing.reason}
                    onChange={(event) => setRemoving({ id: medication.id, reason: event.target.value })}
                  />
                </label>
                <div className="actions">
                  <button
                    type="button"
                    className="btn danger"
                    disabled={busy}
                    onClick={() =>
                      run(async () => {
                        await onCancelOrder(medication.id, removing.reason.trim());
                        setRemoving(null);
                      })
                    }
                  >
                    Yes, remove the order
                  </button>
                  <button type="button" className="btn" onClick={() => setRemoving(null)}>
                    Keep the order
                  </button>
                </div>
              </div>
            ) : null}
            {isOpen ? (
              <OrderDetailRow
                detail={detail.order_details?.items[medication.id]}
                note={detail.order_details?.note ?? ""}
                name={name || "Medication"}
                medicationId={medication.id}
                onEvidence={onEvidence}
              />
            ) : null}
          </article>
          </Fragment>
        );
      })}

      {firstClean === -1 ? sharedCard : null}

      <h4 className="group-head">Full detail, for reference</h4>
      {narrow ? jumpRow : null}
      <Packet
        packet={detail.packet}
        onEvidence={onEvidence}
        onCheck={canReview ? onHistoryCheck : undefined}
        startOpen={detail.packet.attention > 0}
      />
      <Findings
        findings={detail.findings}
        onEvidence={onEvidence}
        startOpen={false}
      />
      <Opioids
        view={detail.opioids}
        onEvidence={onEvidence}
        onCheck={canReview ? onHistoryCheck : undefined}
        onClear={onClear}
        startOpen={false}
      />
      <History
        history={detail.history}
        onEvidence={onEvidence}
        onCheck={canReview ? onHistoryCheck : undefined}
        onClear={onClear}
        startOpen={placed.historyElsewhere > 0}
      />



      {/* Signing off comes after the values and the warnings it covers. */}
      <div id="section-signoff">
        <SignOff state={detail.sign_off} onSignOff={onSignOff} />
      </div>

      <div className="audit">
        <div className="med-head">
          <h3>Signed change log</h3>
          {confirmReset || !canReview ? null : (
            <button
              type="button"
              className="btn danger-outline"
              disabled={busy || detail.audit.length === 0}
              title="Erases your confirmations and corrections on this packet. It asks first."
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
            Nothing yet. Every confirmation and change is recorded here and signed with your name,
            your role and the time.
          </p>
        ) : (
          <ChangeLogList audit={detail.audit} medications={extraction.medications} />
        )}
      </div>

      <RecordLinks caseId={extraction.case_id} audit={detail.audit} />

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
    </aside>
  );
}

const STATE_PILL = {
  attention: {
    className: "pill warn",
    label: "Needs your attention",
    tip: "The software could not find or could not be sure of at least one value. Each one is marked below with the reason.",
  },
  confirmed: {
    className: "pill ok",
    label: "✓ Confirmed",
    tip: "A person has decided on every value of this medication. Each decision is signed in the change log.",
  },
  clean: {
    className: "pill",
    label: "No issues found",
    tip: "The software's checks found nothing wrong. Nobody has confirmed these values yet.",
  },
};

// The values are fine or confirmed, but a warning on the card still waits.
const WARNING_PILL = {
  className: "pill warn",
  label: "Warning to check",
  tip: "The values of this medication have no issue, but a warning about it is waiting for a person. It is listed on this card.",
};

// An order a doctor typed. Nobody "confirmed a reading" of it.
const WRITTEN_PILL = {
  className: "pill edit",
  label: "Written order",
  tip: "A doctor wrote this order in the app. It was not read from a page, so there is no page to check it against.",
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

// A written order can be changed by a doctor and nothing else.
const CHANGE_ONLY: FieldAction[] = [{ label: "Change", action: "edit" }];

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
