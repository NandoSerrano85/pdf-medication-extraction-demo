import { useState } from "react";
import { formatWhen } from "../lib/format";
import type { PrescriptionAnswer } from "../types";

export type OnPrescription = (
  medicationId: string,
  action: "confirm" | "dispute" | "reopen",
  note?: string,
) => Promise<void>;

// What everyone on the packet reads about the prescriber's answer.
export function answerLine(answer: PrescriptionAnswer): string | null {
  const who = answer.name || answer.by || "The prescriber";
  const when = answer.at ? `, ${formatWhen(answer.at)}` : "";
  if (answer.standing === "confirmed") return `${who} confirmed writing this order${when}.`;
  if (answer.standing === "disputed") {
    return `${who} disputes this order${when}${answer.note ? `: ${answer.note}` : "."}`;
  }
  if (!answer.mine) return null;
  return answer.match === "family"
    ? "This order may name you: only the family name matches. Did you write it?"
    : "This order names you as prescriber. Did you write it?";
}

interface Props {
  answer: PrescriptionAnswer | undefined;
  // Given to a doctor only, and used only on their own orders.
  onAnswer?: OnPrescription;
}

export function PrescriberAnswer({ answer, onAnswer }: Props) {
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  if (!answer) return null;
  const line = answerLine(answer);
  if (!line) return null;
  const mine = answer.mine && onAnswer;
  const id = answer.medication_id;

  async function send(action: "confirm" | "dispute" | "reopen", text?: string) {
    if (!onAnswer) return;
    setBusy(true);
    setFailure(null);
    try {
      await onAnswer(id, action, text);
      setNote(null);
    } catch (err) {
      setFailure(err instanceof Error ? err.message : "That did not save.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className={`prescriber-answer ${answer.standing}`}>
      <span className={answer.standing === "disputed" ? "reasons" : "event-meta"}>{line}</span>
      {mine && answer.standing === "open" && note === null ? (
        <span className="actions">
          <button type="button" className="btn" disabled={busy} onClick={() => send("confirm")}>
            Yes, I wrote this
          </button>
          <button type="button" className="btn" disabled={busy} onClick={() => setNote("")}>
            Dispute
          </button>
        </span>
      ) : null}
      {mine && answer.standing === "open" && note !== null ? (
        <span className="reason-box">
          <label className="named-field">
            <span>What is wrong with this order</span>
            <input
              autoFocus
              maxLength={500}
              value={note}
              onChange={(event) => setNote(event.target.value)}
            />
          </label>
          <button
            type="button"
            className="btn primary"
            disabled={busy || note.trim().length < 3}
            onClick={() => send("dispute", note.trim())}
          >
            Dispute this order
          </button>
          <button type="button" className="btn quiet" onClick={() => setNote(null)}>
            Cancel
          </button>
        </span>
      ) : null}
      {mine && answer.standing !== "open" ? (
        <button type="button" className="btn quiet" disabled={busy} onClick={() => send("reopen")}>
          Take back my answer
        </button>
      ) : null}
      {failure ? <span className="reasons">{failure}</span> : null}
    </div>
  );
}
