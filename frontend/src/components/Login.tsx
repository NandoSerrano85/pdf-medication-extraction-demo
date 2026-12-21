import { useState } from "react";
import type { FormEvent } from "react";
import { CodeNeededError, login } from "../api";
import type { SignedIn } from "../api";

// Keep the digits of what was typed or pasted: "123 456" becomes "123456".
export function codeDigits(typed: string): string {
  return typed.replace(/\D/g, "").slice(0, 6);
}

// A recovery code as typed: letters and digits only, whatever the spacing.
export function recoveryTyped(typed: string): string {
  return typed.toLowerCase().replace(/[^a-z0-9]/g, "");
}

export function Login({
  onSignedIn,
  notice,
}: {
  onSignedIn: (session: SignedIn) => void;
  notice?: string | null;
}) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [failure, setFailure] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // Shown once the password is accepted for an account that needs a code.
  const [needsCode, setNeedsCode] = useState(false);
  const [code, setCode] = useState("");
  // The person has no phone at hand and types a recovery code instead.
  const [recovery, setRecovery] = useState(false);
  const codeReady = recovery ? recoveryTyped(code).length === 10 : code.length === 6;

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setFailure(null);
    try {
      onSignedIn(await login(username, password, needsCode ? code : undefined));
    } catch (err) {
      if (err instanceof CodeNeededError) {
        // The password was right. Keep it and ask for the code. The first
        // time this is a prompt, not a failure.
        setFailure(needsCode ? err.message : null);
        setNeedsCode(true);
        setCode("");
      } else {
        setFailure(err instanceof Error ? err.message : "Sign-in failed.");
        setPassword("");
        setNeedsCode(false);
        setRecovery(false);
        setCode("");
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="login">
      <form onSubmit={submit}>
        <div className="brand">
          <div className="mark">Rx</div>
          <div>
            <h1>MedExtract</h1>
            <p>Sign in to review synthetic cases</p>
          </div>
        </div>
        {notice && !failure ? <div className="banner" role="status">{notice}</div> : null}
        {failure ? <div className="banner bad" role="alert">{failure}</div> : null}
        <label>
          Username
          <input
            autoFocus
            autoComplete="username"
            value={username}
            maxLength={80}
            onChange={(event) => setUsername(event.target.value)}
          />
        </label>
        <label>
          Password
          <input
            type="password"
            autoComplete="current-password"
            value={password}
            maxLength={200}
            onChange={(event) => setPassword(event.target.value)}
          />
        </label>
        {needsCode && !recovery ? (
          <label>
            Code from your authenticator app
            <input
              key="code"
              autoFocus
              inputMode="numeric"
              autoComplete="one-time-code"
              value={code}
              maxLength={7}
              placeholder="6 digits"
              onChange={(event) => setCode(codeDigits(event.target.value))}
            />
          </label>
        ) : null}
        {needsCode && recovery ? (
          <label>
            Recovery code (10 letters and digits, works once)
            <input
              key="recovery"
              autoFocus
              autoComplete="off"
              autoCapitalize="none"
              spellCheck={false}
              value={code}
              maxLength={24}
              onChange={(event) => setCode(event.target.value)}
            />
          </label>
        ) : null}
        <button
          type="submit"
          className="primary"
          disabled={busy || !username || !password || (needsCode && !codeReady)}
        >
          {busy
            ? "Signing in…"
            : !needsCode
              ? "Sign in"
              : recovery
                ? "Sign in with recovery code"
                : "Check the code"}
        </button>
        {needsCode ? (
          <button
            type="button"
            className="other-way"
            disabled={busy}
            onClick={() => {
              setRecovery((value) => !value);
              setCode("");
              setFailure(null);
            }}
          >
            {recovery ? "Use the code from my authenticator app" : "No phone? Use a recovery code"}
          </button>
        ) : null}
        <p className="login-note">
          Demo accounts are listed in the README. Synthetic packets only. Not for real patient
          files.
        </p>
      </form>
    </main>
  );
}
