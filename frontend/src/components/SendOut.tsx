import { useRef, useState } from "react";
import { sendLabel, sendQuestion, sendStatus } from "../lib/outbound";
import type { OutboundDestination } from "../types";

interface Props {
  destination: OutboundDestination;
  patient: string | null;
  // Sends, or tries a failed message again. Rejects with the reason.
  onSend: (destination: OutboundDestination) => Promise<void>;
}

// Where sending to one recipient stands, and the button that sends. Sending
// leaves the app and cannot be taken back, so it always asks first.
export function SendOut({ destination, patient, onSend }: Props) {
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const opener = useRef<HTMLButtonElement>(null);
  const running = useRef(false);
  const last = destination.last;
  const state = !destination.on
    ? "off"
    : last?.status === "failed"
      ? "failed"
      : last && destination.up_to_date
        ? "sent"
        : last
          ? "changed"
          : "new";

  function close() {
    setAsking(false);
    // Back to the button that opened the question.
    window.setTimeout(() => opener.current?.focus(), 0);
  }

  async function send() {
    // A quick second click must not send twice.
    if (running.current) return;
    running.current = true;
    setBusy(true);
    setFailure(null);
    try {
      await onSend(destination);
      setAsking(false);
      window.setTimeout(() => opener.current?.focus(), 0);
    } catch (err) {
      setFailure(err instanceof Error ? err.message : "The server did not answer.");
    } finally {
      running.current = false;
      setBusy(false);
    }
  }

  return (
    <div className={`send-out ${state}`} aria-live="polite">
      <p className="send-status">
        {state === "sent" ? "✓ " : null}
        {sendStatus(destination)}
      </p>
      {destination.on && !destination.can_send && destination.why_not ? (
        <p className="findings-note">{destination.why_not}</p>
      ) : null}
      {destination.can_send && !asking ? (
        <div className="actions">
          <button ref={opener} type="button" className="btn" onClick={() => setAsking(true)}>
            {sendLabel(destination)}
          </button>
        </div>
      ) : null}
      {destination.can_send && asking ? (
        <div className="send-ask" role="group" aria-label={sendLabel(destination)}>
          <p>{sendQuestion(destination, patient)}</p>
          <div className="actions">
            <button type="button" className="btn primary" disabled={busy} autoFocus onClick={send}>
              {busy ? "Sending…" : "Send now"}
            </button>
            <button type="button" className="btn" disabled={busy} onClick={close}>
              Do not send
            </button>
          </div>
        </div>
      ) : null}
      {failure ? (
        <p className="reasons" role="alert">
          Nothing was sent. {failure}
        </p>
      ) : null}
    </div>
  );
}
