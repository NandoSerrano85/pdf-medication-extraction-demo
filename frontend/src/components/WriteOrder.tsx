import { useEffect, useRef, useState } from "react";
import type { OrderDraft, OrderWarning } from "../types";

// Saves the order, or answers with the warnings to read first. ``confirm``
// is true once the doctor has read them and writes the order anyway.
export type OnWriteOrder = (draft: OrderDraft, confirm: boolean) => Promise<OrderWarning[] | null>;

export function today(now = new Date()): string {
  const pad = (value: number) => String(value).padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

// What is still missing before the order can be sent, in plain words.
export function missingFromOrder(draft: OrderDraft): string | null {
  if (!draft.medication_name.trim()) return "Give the medication's name.";
  if (!draft.dose.trim()) return "Give the dose with its unit, for example 25 mg.";
  if (/^\s*\d[\d\s.,/]*$/.test(draft.dose)) return "The dose needs its unit, for example 25 mg.";
  if (!draft.frequency.trim()) return "Give how often it is taken, for example twice daily.";
  if (!draft.start_date) return "Give the start date.";
  return null;
}

const EMPTY = (): OrderDraft => ({ medication_name: "", dose: "", frequency: "", start_date: today() });

interface Props {
  onWrite: OnWriteOrder;
}

// A doctor writes a new medication order on the open packet. Given to a
// doctor only.
export function WriteOrder({ onWrite }: Props) {
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState<OrderDraft>(EMPTY);
  const [warnings, setWarnings] = useState<OrderWarning[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const opener = useRef<HTMLButtonElement>(null);
  const wasOpen = useRef(false);

  // When the form closes, the keyboard goes back to the button that opened it.
  useEffect(() => {
    if (wasOpen.current && !open) opener.current?.focus();
    wasOpen.current = open;
  }, [open]);

  function change(field: keyof OrderDraft, value: string) {
    setDraft((current) => ({ ...current, [field]: value }));
    // The warnings were about the order as it read. It reads differently now.
    setWarnings(null);
    setFailure(null);
  }

  function close() {
    setOpen(false);
    setDraft(EMPTY());
    setWarnings(null);
    setFailure(null);
  }

  async function send(confirm: boolean) {
    if (busy) return;
    const missing = missingFromOrder(draft);
    if (missing) {
      setFailure(missing);
      return;
    }
    setBusy(true);
    setFailure(null);
    try {
      const shown = await onWrite(draft, confirm);
      if (shown === null) close();
      else setWarnings(shown);
    } catch (err) {
      setFailure(err instanceof Error ? err.message : "The order was not saved.");
    } finally {
      setBusy(false);
    }
  }

  if (!open) {
    return (
      <p className="write-order-open">
        <button ref={opener} type="button" className="btn" onClick={() => setOpen(true)}>
          Write a new order
        </button>
      </p>
    );
  }

  return (
    <form
      className="write-order"
      aria-label="New medication order"
      onSubmit={(event) => {
        event.preventDefault();
        void send(false);
      }}
    >
      <h3>New medication order</h3>
      <p className="findings-note">
        It joins this packet's medications with you as prescriber, and is checked against the
        written rules before it is saved. Nothing is sent to a pharmacy.
      </p>
      <div className="order-fields">
        <label className="named-field wide">
          <span>Medication</span>
          <input
            autoFocus
            maxLength={120}
            autoComplete="off"
            value={draft.medication_name}
            onChange={(event) => change("medication_name", event.target.value)}
          />
        </label>
        <label className="named-field">
          <span>Dose, with its unit (25 mg)</span>
          <input
            maxLength={120}
            autoComplete="off"
            value={draft.dose}
            onChange={(event) => change("dose", event.target.value)}
          />
        </label>
        <label className="named-field">
          <span>How often (twice daily)</span>
          <input
            maxLength={120}
            autoComplete="off"
            value={draft.frequency}
            onChange={(event) => change("frequency", event.target.value)}
          />
        </label>
        <label className="named-field">
          <span>Start date</span>
          <input
            type="date"
            value={draft.start_date}
            onChange={(event) => change("start_date", event.target.value)}
          />
        </label>
      </div>
      {warnings ? (
        <div className="order-warnings" role="alert">
          <h4>
            {warnings.length === 1 ? "1 warning" : `${warnings.length} warnings`} on this order. It
            is not saved yet.
          </h4>
          <ul>
            {warnings.map((item) => (
              <li key={`${item.kind}-${item.message}`}>
                <strong>{item.title}</strong>
                <span>{item.message}</span>
              </li>
            ))}
          </ul>
          <p className="findings-note">
            Writing it anyway records these warnings with your name in the change log.
          </p>
        </div>
      ) : null}
      {failure ? <p className="reasons" role="alert">Not saved: {failure}</p> : null}
      <div className="actions">
        {warnings ? (
          <button type="button" className="btn primary" disabled={busy} onClick={() => send(true)}>
            Write the order anyway
          </button>
        ) : (
          <button type="submit" className="btn primary" disabled={busy}>
            {busy ? "Checking…" : "Write the order"}
          </button>
        )}
        <button type="button" className="btn" disabled={busy} onClick={close}>
          Cancel
        </button>
      </div>
    </form>
  );
}
