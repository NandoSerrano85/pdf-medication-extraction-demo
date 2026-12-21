import { useEffect, useRef, useState } from "react";
import { priorAuthPdfUrl } from "../api";
import { formatWhen } from "../lib/format";
import { roleLabel } from "../lib/changelog";
import type { PriorAuthDraft, PriorAuthItem } from "../types";

export type OnPriorAuth = (
  medicationId: string,
  action: "prepare" | "withdraw",
  draft?: PriorAuthDraft,
) => Promise<void>;

// The one sentence that says where the request for a medication stands, or
// null when there is none.
// ``sending``: the owner has set up sending to the insurer.
export function priorAuthLine(item: PriorAuthItem, sending = false): string | null {
  if (!item.request) return null;
  const who = `${item.request.name}${item.request.role ? `, ${roleLabel(item.request.role)}` : ""}`;
  if (item.status === "out_of_date") {
    return "The order changed after the prior authorization request was prepared, so the request is out of date.";
  }
  if (item.held.length > 0) {
    return "A prior authorization request was prepared, but a value it needs is waiting for review again.";
  }
  const urgent = item.request.urgency === "urgent" ? "Urgent prior" : "Prior";
  return `${urgent} authorization request prepared by ${who}, ${formatWhen(item.request.at)}. ${sending ? "It goes with the insurance list when that is sent." : "Not sent."}`;
}

// Why the form cannot be sent yet, in plain words.
export function missingFromRequest(draft: PriorAuthDraft): string | null {
  if (draft.reason.trim().length < 10) {
    return "Say why the patient needs this medication, in a sentence.";
  }
  return null;
}

interface Props {
  item: PriorAuthItem | undefined;
  caseId: string;
  // What the packet does not give (insurer, member number), in plain words.
  missing: string[];
  note: string;
  // Whether the medication's card is open. A request that exists always shows.
  cardOpen: boolean;
  // Given to a nurse or a doctor only.
  onPriorAuth?: OnPriorAuth;
  // The owner has set up sending to the insurer.
  sending?: boolean;
}

export function PriorAuth({ item, caseId, missing, note, cardOpen, onPriorAuth, sending }: Props) {
  const [form, setForm] = useState<PriorAuthDraft | null>(null);
  const [shown, setShown] = useState(false);
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const [copied, setCopied] = useState<"yes" | "failed" | null>(null);
  const opener = useRef<HTMLButtonElement>(null);
  const hadForm = useRef(false);

  useEffect(() => {
    if (hadForm.current && form === null) opener.current?.focus();
    hadForm.current = form !== null;
  }, [form]);

  if (!item) return null;
  const line = priorAuthLine(item, sending);
  if (!line && !cardOpen) return null;
  const current = item.status === "prepared" && item.held.length === 0 && item.document;
  const name = item.medication_name;

  async function run(task: () => Promise<void>, fallback: string) {
    if (busy) return;
    setBusy(true);
    setFailure(null);
    try {
      await task();
    } catch (err) {
      setFailure(err instanceof Error ? err.message : fallback);
    } finally {
      setBusy(false);
    }
  }

  function prepare() {
    if (!form || !onPriorAuth) return;
    const lacking = missingFromRequest(form);
    if (lacking) {
      setFailure(lacking);
      return;
    }
    void run(async () => {
      await onPriorAuth(item!.medication_id, "prepare", form);
      setForm(null);
      setShown(true);
    }, "The request was not saved.");
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(item?.text ?? "");
      setCopied("yes");
    } catch {
      setCopied("failed");
    }
  }

  const set = (field: keyof PriorAuthDraft, value: string) => {
    setForm((draft) => (draft ? { ...draft, [field]: value } : draft));
    setFailure(null);
  };

  return (
    <div className={`prior-auth ${item.status}`}>
      {line ? (
        <p className={current ? "event-meta" : "reasons"}>{line}</p>
      ) : null}

      {form ? (
        <form
          className="prior-auth-form"
          aria-label={`Prior authorization request for ${name}`}
          onSubmit={(event) => {
            event.preventDefault();
            prepare();
          }}
        >
          <h4>Prior authorization request for {name}</h4>
          <p className="findings-note">
            The patient, insurer, prescriber and order are filled in from this packet. {note}
          </p>
          {missing.length > 0 ? (
            <p className="findings-note">
              Not on this packet, so left blank on the request: {missing.join(", ")}.
            </p>
          ) : null}
          <fieldset className="urgency">
            <legend>How urgent</legend>
            <label>
              <input
                type="radio"
                name={`urgency-${item.medication_id}`}
                checked={form.urgency === "standard"}
                onChange={() => set("urgency", "standard")}
              />
              Standard
            </label>
            <label>
              <input
                type="radio"
                name={`urgency-${item.medication_id}`}
                checked={form.urgency === "urgent"}
                onChange={() => set("urgency", "urgent")}
              />
              Urgent: waiting could seriously harm the patient
            </label>
          </fieldset>
          <label className="named-field">
            <span>Why the patient needs this medication</span>
            <textarea
              autoFocus
              rows={3}
              maxLength={1000}
              value={form.reason}
              onChange={(event) => set("reason", event.target.value)}
            />
          </label>
          <label className="named-field">
            <span>Tried before, and what happened (optional)</span>
            <textarea
              rows={2}
              maxLength={1000}
              value={form.tried}
              onChange={(event) => set("tried", event.target.value)}
            />
          </label>
          <label className="named-field">
            <span>Diagnosis</span>
            <input
              maxLength={300}
              value={form.diagnosis}
              onChange={(event) => set("diagnosis", event.target.value)}
            />
          </label>
          <label className="named-field">
            <span>Quantity and days of supply (optional)</span>
            <input
              maxLength={300}
              value={form.quantity}
              onChange={(event) => set("quantity", event.target.value)}
            />
          </label>
          {failure ? <p className="reasons" role="alert">Not saved: {failure}</p> : null}
          <div className="actions">
            <button type="submit" className="btn primary" disabled={busy}>
              Prepare the request
            </button>
            <button type="button" className="btn" disabled={busy} onClick={() => setForm(null)}>
              Cancel
            </button>
          </div>
        </form>
      ) : null}

      {!form && item.held.length > 0 && cardOpen ? (
        <p className="findings-note">
          A prior authorization request can be prepared once this is settled:{" "}
          {item.held.join(". ")}.
        </p>
      ) : null}

      {!form && !asking ? (
        <div className="actions">
          {current ? (
            <>
              <a className="btn" href={priorAuthPdfUrl(caseId, item.medication_id)} download>
                Download request
              </a>
              <button type="button" className="btn" onClick={copy}>
                {copied === "yes" ? "Copied ✓" : "Copy request text"}
              </button>
              <button
                type="button"
                className="btn quiet"
                aria-expanded={shown}
                onClick={() => setShown((value) => !value)}
              >
                {shown ? "Hide request" : "Show request"}
              </button>
            </>
          ) : null}
          {onPriorAuth && item.held.length === 0 && (cardOpen || item.request) ? (
            <button
              ref={opener}
              type="button"
              className="btn quiet"
              onClick={() => {
                setFailure(null);
                setForm({ ...item.start });
              }}
            >
              {item.status === "none"
                ? "Prepare prior authorization"
                : item.status === "out_of_date"
                  ? "Prepare request again"
                  : "Change request"}
            </button>
          ) : null}
          {onPriorAuth && item.request ? (
            <button type="button" className="btn quiet" onClick={() => setAsking(true)}>
              Take back request
            </button>
          ) : null}
        </div>
      ) : null}

      {asking ? (
        <div className="banner confirm" role="alertdialog" aria-label="Take back request">
          <p>
            Take back the prior authorization request for {name}? What was typed for it is
            removed. The change log keeps that it was prepared.
          </p>
          <div className="actions">
            <button
              type="button"
              className="btn danger"
              disabled={busy}
              onClick={() =>
                run(async () => {
                  await onPriorAuth?.(item.medication_id, "withdraw");
                  setAsking(false);
                  setShown(false);
                }, "The request was not taken back.")
              }
            >
              Yes, take it back
            </button>
            <button type="button" className="btn" onClick={() => setAsking(false)}>
              Keep the request
            </button>
          </div>
        </div>
      ) : null}
      {!form && failure ? <p className="reasons" role="alert">{failure}</p> : null}
      {copied === "failed" ? (
        <p className="reasons">Your browser blocked copying. Use Download request instead.</p>
      ) : null}

      {current && shown && item.document ? (
        <div className="prior-auth-doc">
          <p className="findings-note">{item.document.notice}</p>
          {item.document.sections.map((section) => (
            <section key={section.heading}>
              <h5>{section.heading}</h5>
              <dl className="facts">
                {section.lines.map((row, index) => (
                  <div key={`${row.label}-${index}`}>
                    <dt>{row.label}</dt>
                    <dd>{row.value}</dd>
                  </div>
                ))}
              </dl>
            </section>
          ))}
        </div>
      ) : null}
    </div>
  );
}
