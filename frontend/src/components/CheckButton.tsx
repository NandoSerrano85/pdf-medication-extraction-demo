import { useState } from "react";
import { formatDate } from "../lib/format";
import type { SettledMark } from "../types";

export type OnCheck = (key: string, action: "confirm" | "reopen") => Promise<void>;
// Given to a doctor only: clear a warning with a reason, or put it back.
export type OnClear = (key: string, action: "clear" | "restore", reason?: string) => Promise<void>;

export function settledLine(check: SettledMark): string {
  const when = check.settled_at ? `, ${formatDate(check.settled_at.slice(0, 10))}` : "";
  if (check.cleared) {
    const reason = check.cleared_reason ? `: ${check.cleared_reason}` : "";
    return `Cleared by ${check.cleared_by || check.settled_by || "a doctor"}${when}${reason}`;
  }
  return `Checked against the page by ${check.settled_by || "a reviewer"}${when}`;
}

// "2 to check, 1 checked", for the pill at the top of a section.
export function countLine(open: number, settled: number): string {
  if (open > 0) return `${open} to check${settled ? `, ${settled} checked` : ""}`;
  return settled ? `All ${settled} checked` : "Nothing to check";
}

// Which buttons one check offers. A reviewer records a check or takes it
// back. A doctor can also clear the warning. Once a doctor has cleared it,
// only a doctor can put it back.
export function checkActions(
  check: SettledMark,
  canCheck: boolean,
  canClear: boolean,
): ("confirm" | "reopen" | "clear" | "restore")[] {
  if (check.cleared) return canClear ? ["restore"] : [];
  const actions: ("confirm" | "reopen" | "clear")[] = [];
  if (canCheck) actions.push(check.settled ? "reopen" : "confirm");
  if (canClear) actions.push("clear");
  return actions;
}

// Who checked a finding, and the buttons that record or take back the check.
// Without onCheck (a role that cannot review) it only shows who checked.
// With onClear (a doctor) it also offers to clear the warning with a reason.
export function CheckButton({
  check,
  onCheck,
  onClear,
}: {
  check?: SettledMark;
  onCheck?: OnCheck;
  onClear?: OnClear;
}) {
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const [reason, setReason] = useState<string | null>(null);
  if (!check) return null;
  const mark = check;
  const actions = checkActions(mark, Boolean(onCheck), Boolean(onClear));

  async function run(task: () => Promise<void> | undefined) {
    setBusy(true);
    setFailure(null);
    try {
      await task();
      setReason(null);
    } catch (err) {
      setFailure(err instanceof Error ? err.message : "That did not save.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      {mark.settled ? <span className="event-meta">{settledLine(mark)}</span> : null}
      {actions.includes("confirm") || actions.includes("reopen") ? (
        <button
          type="button"
          className={mark.settled ? "btn quiet" : "btn"}
          disabled={busy}
          onClick={() => run(() => onCheck?.(mark.key, mark.settled ? "reopen" : "confirm"))}
        >
          {mark.settled ? "Undo" : "I checked this against the page"}
        </button>
      ) : null}
      {actions.includes("clear") && reason === null ? (
        <button type="button" className="btn" disabled={busy} onClick={() => setReason("")}>
          Clear this warning
        </button>
      ) : null}
      {actions.includes("clear") && reason !== null ? (
        <span className="reason-box">
          <label className="named-field">
            <span>Reason for clearing this warning (kept in the change history)</span>
            <input
              autoFocus
              maxLength={500}
              value={reason}
              onChange={(event) => setReason(event.target.value)}
            />
          </label>
          <button
            type="button"
            className="btn primary"
            disabled={busy || reason.trim().length < 3}
            onClick={() => run(() => onClear?.(mark.key, "clear", reason.trim()))}
          >
            Clear as the doctor
          </button>
          <button type="button" className="btn quiet" onClick={() => setReason(null)}>
            Cancel
          </button>
        </span>
      ) : null}
      {actions.includes("restore") ? (
        <button
          type="button"
          className="btn quiet"
          disabled={busy}
          onClick={() => run(() => onClear?.(mark.key, "restore"))}
        >
          Put this warning back
        </button>
      ) : null}
      {failure ? <span className="reasons">{failure}</span> : null}
    </>
  );
}
