import { useState } from "react";
import { formatWhen } from "../lib/format";
import type { SignOff as SignOffState } from "../types";

// The one sentence that says where the doctor's sign-off stands.
export function signOffLine(state: SignOffState): string {
  if (state.signed) {
    const left = state.open_warnings
      ? ` ${state.open_warnings} ${state.open_warnings === 1 ? "warning was" : "warnings were"} not cleared.`
      : "";
    return `Signed off by ${state.name || state.by}, ${formatWhen(state.at || "")}.${left}`;
  }
  if (state.stale) {
    const count = state.changes_since;
    return `${state.name || state.by} signed off, then ${count} ${count === 1 ? "change was" : "changes were"} made. The list as it stands is not signed off.`;
  }
  if (state.medications === 0) return "There is no medication to sign off.";
  if (state.waiting > 0) {
    return `${state.waiting} ${state.waiting === 1 ? "value still waits" : "values still wait"} for review. A doctor can sign off once ${state.waiting === 1 ? "it is" : "they are"} confirmed or corrected.`;
  }
  if (state.unconfirmed > 0) {
    return `Nothing is flagged, but a reviewer has not confirmed ${state.unconfirmed} ${state.unconfirmed === 1 ? "value" : "values"}. A doctor can still sign off.`;
  }
  return "Reviewed and waiting for a doctor's sign-off.";
}

// What a doctor is told before signing with warnings still open.
export function signWarning(state: SignOffState): string | null {
  const parts = [];
  if (state.open_warnings) {
    const count = state.open_warnings;
    parts.push(`${count} history or opioid ${count === 1 ? "warning is" : "warnings are"} not cleared`);
  }
  if (state.unconfirmed) {
    const count = state.unconfirmed;
    parts.push(`${count} ${count === 1 ? "value is" : "values are"} not confirmed by a reviewer`);
  }
  return parts.length ? `${parts.join(" and ")}. Signing records that.` : null;
}

interface Props {
  state: SignOffState;
  // Given to a doctor only. Without it the panel only reports.
  onSignOff?: (action: "sign" | "withdraw", note?: string) => Promise<void>;
}

export function SignOff({ state, onSignOff }: Props) {
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const [note, setNote] = useState("");

  async function send(action: "sign" | "withdraw") {
    if (!onSignOff) return;
    setBusy(true);
    setFailure(null);
    try {
      await onSignOff(action, action === "sign" ? note.trim() : "");
      setNote("");
    } catch (err) {
      setFailure(err instanceof Error ? err.message : "That did not save.");
    } finally {
      setBusy(false);
    }
  }

  const warning = signWarning(state);
  return (
    <section className={state.signed ? "sign-off signed" : "sign-off"} aria-live="polite">
      <div className="med-head">
        <h3>Doctor's sign-off</h3>
        <span className={state.signed ? "pill ok" : state.stale ? "pill warn" : "pill"}>
          {state.signed ? "✓ Signed off" : state.stale ? "Needs signing again" : "Not signed"}
        </span>
      </div>
      <p>{signOffLine(state)}</p>
      {state.signed && state.note ? <p className="event-meta">“{state.note}”</p> : null}
      {onSignOff && !state.signed && state.can_sign ? (
        <>
          {warning ? <p className="reasons">{warning}</p> : null}
          <label className="named-field">
            <span>Note with the sign-off (optional)</span>
            <input
              maxLength={500}
              value={note}
              onChange={(event) => setNote(event.target.value)}
            />
          </label>
          <div className="actions">
            <button type="button" className="btn primary" disabled={busy} onClick={() => send("sign")}>
              Sign off the medication list
            </button>
          </div>
        </>
      ) : null}
      {onSignOff && (state.signed || state.stale) ? (
        <div className="actions">
          <button type="button" className="btn quiet" disabled={busy} onClick={() => send("withdraw")}>
            Withdraw the sign-off
          </button>
        </div>
      ) : null}
      {failure ? <p className="reasons">{failure}</p> : null}
    </section>
  );
}
