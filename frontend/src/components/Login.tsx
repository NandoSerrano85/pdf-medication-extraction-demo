import { useState } from "react";
import type { FormEvent } from "react";
import { login } from "../api";
import type { User } from "../types";

export function Login({ onSignedIn }: { onSignedIn: (user: User) => void }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [failure, setFailure] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setFailure(null);
    try {
      onSignedIn(await login(username, password));
    } catch (err) {
      setFailure(err instanceof Error ? err.message : "Sign-in failed.");
      setPassword("");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="login">
      <form onSubmit={submit}>
        <div className="brand">
          <div className="mark">Rx</div>
          <div>
            <h1>MedExtract</h1>
            <p>Sign in to review synthetic cases</p>
          </div>
        </div>
        {failure ? <div className="banner bad">{failure}</div> : null}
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
        <button type="submit" className="primary" disabled={busy || !username || !password}>
          {busy ? "Signing in…" : "Sign in"}
        </button>
        <p className="login-note">
          Demo accounts are listed in the README. Synthetic packets only. Not for real patient
          files.
        </p>
      </form>
    </div>
  );
}
