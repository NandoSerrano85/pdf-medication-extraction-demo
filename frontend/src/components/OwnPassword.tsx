import { useState } from "react";
import type { FormEvent } from "react";
import { changeOwnPassword } from "../api";

// A small form, opened from the header, to change your own password.
export function OwnPassword({ onClose }: { onClose: () => void }) {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const [failure, setFailure] = useState<string | null>(null);
  const [done, setDone] = useState(false);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (next !== again) {
      setFailure("The two new passwords differ.");
      return;
    }
    setBusy(true);
    setFailure(null);
    try {
      await changeOwnPassword(current, next);
      setDone(true);
    } catch (err) {
      setFailure(err instanceof Error ? err.message : "That did not save.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="findings own-password">
      <div className="med-head">
        <h3>Change your password</h3>
        <button type="button" className="btn quiet" onClick={onClose}>
          Close
        </button>
      </div>
      {done ? (
        <div className="banner" role="status">Your password is changed. Use it at your next sign-in.</div>
      ) : (
        <form className="account-form" onSubmit={submit}>
          <p className="findings-note">
            At least 12 characters. A few plain words are fine. Not your username.
          </p>
          {failure ? <div className="banner bad" role="alert">{failure}</div> : null}
          <label>
            Current password
            <input
              type="password"
              autoComplete="current-password"
              value={current}
              onChange={(e) => setCurrent(e.target.value)}
            />
          </label>
          <label>
            New password
            <input
              type="password"
              autoComplete="new-password"
              value={next}
              onChange={(e) => setNext(e.target.value)}
            />
          </label>
          <label>
            New password again
            <input
              type="password"
              autoComplete="new-password"
              value={again}
              onChange={(e) => setAgain(e.target.value)}
            />
          </label>
          <button type="submit" className="btn" disabled={busy || !current || next.length < 12}>
            Change password
          </button>
        </form>
      )}
    </section>
  );
}
