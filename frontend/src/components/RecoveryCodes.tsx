import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import { fetchRecoveryStatus, makeRecoveryCodes } from "../api";
import type { RecoveryStatus } from "../api";

// "You have 3 unused recovery codes."
export function recoveryLine(left: number): string {
  if (left === 0) return "You have no recovery codes yet.";
  return `You have ${left} unused recovery ${left === 1 ? "code" : "codes"}.`;
}

// What a person is told after they signed in with a recovery code.
export function usedRecoveryLine(left: number): string {
  const rest =
    left === 0
      ? "That was your last one."
      : `You have ${left} unused ${left === 1 ? "code" : "codes"} left.`;
  return `You signed in with a recovery code. It will not work again. ${rest} If your phone is gone, ask the admin for a new sign-in code, then make new recovery codes from the account menu.`;
}

// A small form, opened from the account menu, to make your own recovery
// codes: each one signs you in once when your phone is not at hand.
export function RecoveryCodes({ onClose }: { onClose: () => void }) {
  const [status, setStatus] = useState<RecoveryStatus | null>(null);
  const [loadFailure, setLoadFailure] = useState<string | null>(null);
  const [current, setCurrent] = useState("");
  const [failure, setFailure] = useState<string | null>(null);
  const [codes, setCodes] = useState<string[] | null>(null);
  const [copied, setCopied] = useState<boolean | null>(null);
  const [busy, setBusy] = useState(false);
  // A quick second click must not make a second set: the first set would
  // stop working before anyone saw it.
  const sending = useRef(false);

  useEffect(() => {
    let cancel = false;
    fetchRecoveryStatus()
      .then((found) => {
        if (!cancel) setStatus(found);
      })
      .catch((err: Error) => {
        if (!cancel) setLoadFailure(err.message);
      });
    return () => {
      cancel = true;
    };
  }, []);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (sending.current) return;
    sending.current = true;
    setBusy(true);
    setFailure(null);
    try {
      const made = await makeRecoveryCodes(current);
      setCodes(made);
      setCurrent("");
    } catch (err) {
      setFailure(
        `No new codes were made. ${err instanceof Error ? err.message : "Try again."}`,
      );
    } finally {
      sending.current = false;
      setBusy(false);
    }
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText((codes ?? []).join("\n"));
      setCopied(true);
    } catch {
      // The browser would not copy. The codes are on screen to copy by hand.
      setCopied(false);
    }
  }

  return (
    <section className="findings own-password recovery-codes">
      <div className="med-head">
        <h3>Recovery codes</h3>
        <button type="button" className="btn quiet" onClick={onClose}>
          {codes ? "I have saved them" : "Close"}
        </button>
      </div>
      <p className="findings-note">
        A recovery code signs you in once, in place of the code from your authenticator app, when
        your phone is lost or not with you. Keep them on paper or in a password manager, not on
        the same phone.
      </p>
      {loadFailure ? (
        <div className="banner bad" role="alert">
          Your recovery codes could not be checked. {loadFailure}
        </div>
      ) : null}
      {codes ? (
        <div className="banner shown-once" role="status">
          <strong>Shown once. Save these {codes.length} codes now.</strong>
          <ol className="code-list">
            {codes.map((code) => (
              <li key={code}>
                <code>{code}</code>
              </li>
            ))}
          </ol>
          <span>Each code works once. Any codes you made before have stopped working.</span>
          <button type="button" className="btn" onClick={() => void copy()}>
            {copied ? "Codes copied" : "Copy the codes"}
          </button>
          {copied === false ? (
            <span role="alert">The browser would not copy. Select the codes and copy them by hand.</span>
          ) : null}
        </div>
      ) : status && !status.available ? (
        <p role="status">
          Your account signs in with a password only, so there is no sign-in code for a recovery
          code to stand in for. Ask the admin to set up a sign-in code first.
        </p>
      ) : status ? (
        <form className="account-form" onSubmit={submit}>
          <p role="status">
            {recoveryLine(status.left)}{" "}
            {status.left > 0
              ? `Making a new set of ${status.size} stops the ones you have now.`
              : `A set has ${status.size} codes.`}
          </p>
          {failure ? <div className="banner bad" role="alert">{failure}</div> : null}
          <label>
            Current password
            <input
              type="password"
              autoComplete="current-password"
              value={current}
              maxLength={200}
              onChange={(e) => setCurrent(e.target.value)}
            />
          </label>
          <button type="submit" className="btn" disabled={busy || !current}>
            {busy ? "Making codes…" : "Make new recovery codes"}
          </button>
        </form>
      ) : loadFailure ? null : (
        <p role="status">Checking your recovery codes…</p>
      )}
    </section>
  );
}
