import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import { addAccount, changeAccount, fetchAccounts } from "../api";
import type {
  Account,
  AccountAction,
  AccountList,
  AccountSecrets,
  RemovedAccount,
} from "../api";
import { roleName } from "../lib/profile";

// "Noor Nurse, clinician, password and code"
export function accountLine(account: Account): string {
  const how = account.second_step ? "password and code" : "password only";
  const off = account.disabled ? ", turned off" : "";
  const locked = account.locked ? ", locked after failed sign-ins" : "";
  const sees =
    account.sees_all === undefined || account.role === "admin"
      ? ""
      : account.sees_all
        ? ", sees all patients"
        : ", sees assigned patients only";
  const spare =
    account.second_step && account.recovery_codes !== undefined
      ? `, ${countOf(account.recovery_codes, "unused recovery code")}`
      : "";
  return `${account.name}, ${roleName(account.role)}, ${how}${spare}${sees}${off}${locked}`;
}

function countOf(count: number, thing: string): string {
  return `${count === 0 ? "no" : count} ${thing}${count === 1 ? "" : "s"}`;
}

// What changing an account's role will do, said before the admin agrees.
export function roleChangeFacts(account: Account, role: string): string[] {
  const assigned = account.assigned ?? 0;
  const facts: string[] = [];
  if (role === "admin") {
    facts.push("As an admin they will see every patient and manage accounts.");
    if (assigned > 0) {
      facts.push(`The ${countOf(assigned, "patient")} assigned to them will be taken off.`);
    }
  } else if (account.role === "admin") {
    facts.push("They will see no patient until you assign one to them.");
  } else if (assigned > 0) {
    facts.push(`They keep the ${countOf(assigned, "patient")} assigned to them.`);
  }
  facts.push(
    `They will be signed out. What they already signed stays in the change log as ${roleName(account.role)}.`,
  );
  return facts;
}

// What removing an account will do, said before the admin agrees.
export function removeFacts(account: Account): string[] {
  const assigned = account.assigned ?? 0;
  return [
    "They will not be able to sign in again, and this cannot be undone.",
    assigned > 0
      ? `The ${countOf(assigned, "patient")} assigned to them will have to be assigned to someone else.`
      : "No patient is assigned to them.",
    `What they signed stays in the change log under ${account.name}. The username ${account.username} is never given to anyone else.`,
  ];
}

// What the screen says once a role change or a removal has been saved.
export function changeDone(result: AccountSecrets): string | null {
  const taken = result.unassigned ?? 0;
  const off =
    taken > 0 ? ` ${countOf(taken, "patient")} taken off them: assign ${taken === 1 ? "it" : "them"} to someone else under "Who sees which patient".` : "";
  if (result.role && result.was) {
    return `${result.username} is now ${roleName(result.role)} (was ${roleName(result.was)}) and was signed out.${off}`;
  }
  if (result.name) {
    return `The account ${result.username} (${result.name}) was removed. What they signed is still in the change log.${off}`;
  }
  return null;
}

// "Dana Reyes, Adjuster, removed 2026-12-19 by boss"
export function removedLine(account: RemovedAccount): string {
  const when = account.removed_at ? ` ${account.removed_at.slice(0, 10)}` : "";
  const by = account.removed_by ? ` by ${account.removed_by}` : "";
  return `${account.name}, ${roleName(account.role)}, removed${when}${by}`;
}

// What to tell the admin after a change that makes a new password or secret.
export function shownOnce(secrets: AccountSecrets): string[] {
  const lines: string[] = [];
  if (secrets.password) lines.push(`Password: ${secrets.password}`);
  if (secrets.totp_secret) lines.push(`Authenticator secret: ${secrets.totp_secret}`);
  return lines;
}

const CONFIRM: Record<AccountAction, string> = {
  reset_password: "Make a new password for",
  reset_code: "Make a new sign-in code secret for",
  disable: "Turn off",
  enable: "Turn on",
  all_patients: "Let every patient be seen by",
  assigned_only: "Show only assigned patients to",
  set_role: "Change the role of",
  remove: "Remove",
};

// These two say what they will do in a box of their own before anything is
// saved, instead of asking for a second click on the same button.
const ASKS_IN_A_BOX: AccountAction[] = ["set_role", "remove"];

// The buttons one account gets. Seeing all patients is a choice only for a
// nurse, doctor or adjuster: an admin always sees all.
export function accountActions(account: Account, me: string): AccountAction[] {
  // An admin cannot turn off, remove or change the role of the account they
  // are signed in with, so they cannot lock themselves out.
  const mine = account.username === me;
  if (account.disabled) return mine ? ["enable"] : ["enable", "remove"];
  const actions: AccountAction[] = ["reset_password", "reset_code"];
  if (account.sees_all !== undefined && account.role !== "admin") {
    actions.push(account.sees_all ? "assigned_only" : "all_patients");
  }
  if (!mine) actions.push("set_role", "disable", "remove");
  return actions;
}

export function Accounts({ me }: { me: string }) {
  const [list, setList] = useState<AccountList | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  const [shown, setShown] = useState<AccountSecrets | null>(null);
  const [busy, setBusy] = useState(false);
  const [username, setUsername] = useState("");
  const [name, setName] = useState("");
  const [role, setRole] = useState("clinician");
  // The change waiting for a second click, as "action:username".
  const [asking, setAsking] = useState<string | null>(null);
  // The role chosen in the box that asks about a role change.
  const [newRole, setNewRole] = useState("");
  // What a role change or a removal did, shown until the admin closes it.
  const [done, setDone] = useState<string | null>(null);
  const doneBox = useRef<HTMLDivElement | null>(null);
  // A quick second click must not send a change twice.
  const sending = useRef(false);

  useEffect(() => {
    if (done) doneBox.current?.focus();
  }, [done]);

  // Close the box that asks, and put the keyboard back on its button.
  function stopAsking(key: string) {
    setAsking(null);
    window.setTimeout(() => document.getElementById(`account-${key}`)?.focus(), 0);
  }

  async function load() {
    try {
      setList(await fetchAccounts());
    } catch {
      // An older server has no accounts list. The log below still shows.
    }
  }

  useEffect(() => {
    void load();
  }, []);

  async function run(work: () => Promise<AccountSecrets>) {
    if (sending.current) return;
    sending.current = true;
    setBusy(true);
    setFailure(null);
    setShown(null);
    setDone(null);
    setAsking(null);
    try {
      const result = await work();
      if (shownOnce(result).length > 0) setShown(result);
      setDone(changeDone(result));
      await load();
    } catch (err) {
      setFailure(
        `Nothing was changed. ${err instanceof Error ? err.message : "Try again."}`,
      );
    } finally {
      sending.current = false;
      setBusy(false);
    }
  }

  function add(event: FormEvent) {
    event.preventDefault();
    void run(async () => {
      const made = await addAccount(username, name, role);
      setUsername("");
      setName("");
      return made;
    });
  }

  if (!list || list.accounts.length === 0) return null;
  const editable = list.editable === true;

  return (
    <section className="findings accounts">
      <div className="med-head">
        <h3>Accounts</h3>
        <span className={list.code_required ? "pill ok" : "pill warn"}>
          {list.code_required ? "Sign-in code required" : "Sign-in code optional"}
        </span>
      </div>
      <p className="findings-note">
        Who can sign in.{" "}
        {editable
          ? "A new password or secret is shown once, here, for you to pass on. Neither is written to the log, and the password is kept only as a hash."
          : "Accounts are changed in the accounts file on the server, not here."}
      </p>
      {failure ? <div className="banner bad" role="alert">{failure}</div> : null}
      {shown ? (
        <div className="banner shown-once" role="status">
          <strong>Shown once for {shown.username}. Copy it now.</strong>
          {shownOnce(shown).map((line) => (
            <code key={line}>{line}</code>
          ))}
          {shown.totp_uri ? <code>{shown.totp_uri}</code> : null}
          <button type="button" className="btn quiet" onClick={() => setShown(null)}>
            I have copied it
          </button>
        </div>
      ) : null}
      {done ? (
        <div className="banner account-done" role="status" tabIndex={-1} ref={doneBox}>
          <span>{done}</span>
          <button type="button" className="btn" onClick={() => setDone(null)}>
            OK
          </button>
        </div>
      ) : null}
      <ul>
        {list.accounts.map((account) => {
          const roles = (list.roles ?? []).filter((item) => item !== account.role);
          const role = roles.includes(newRole) ? newRole : (roles[0] ?? "");
          return (
            <li key={account.username} className={account.disabled ? "off" : undefined}>
              <span>{account.username}</span>
              {accountLine(account)}
              {editable ? (
                <div className="value-line">
                  {accountActions(account, me).map((action) => {
                    const key = `${action}:${account.username}`;
                    const inBox = ASKS_IN_A_BOX.includes(action);
                    return (
                      <button
                        key={action}
                        id={`account-${key}`}
                        type="button"
                        className={
                          asking === key && !inBox
                            ? "btn"
                            : action === "remove"
                              ? "btn quiet apart"
                              : "btn quiet"
                        }
                        disabled={busy}
                        aria-expanded={inBox ? asking === key : undefined}
                        onClick={() =>
                          asking !== key
                            ? setAsking(key)
                            : inBox
                              ? stopAsking(key)
                              : void run(() => changeAccount(account.username, action))
                        }
                      >
                        {asking === key && !inBox
                          ? `${CONFIRM[action]} ${account.username}? Click again`
                          : LABELS[action]}
                      </button>
                    );
                  })}
                </div>
              ) : null}
              {editable && asking === `set_role:${account.username}` ? (
                <div className="banner confirm account-ask">
                  <label>
                    New role for {account.name} ({account.username}), now{" "}
                    {roleName(account.role)}
                    <select autoFocus value={role} onChange={(e) => setNewRole(e.target.value)}>
                      {roles.map((item) => (
                        <option key={item} value={item}>
                          {roleName(item)}
                        </option>
                      ))}
                    </select>
                  </label>
                  <ul>
                    {roleChangeFacts(account, role).map((fact) => (
                      <li key={fact}>{fact}</li>
                    ))}
                  </ul>
                  <div className="value-line">
                    <button
                      type="button"
                      className="btn primary"
                      disabled={busy || !role}
                      onClick={() =>
                        void run(() => changeAccount(account.username, "set_role", role))
                      }
                    >
                      Change role to {roleName(role)}
                    </button>
                    <button
                      type="button"
                      className="btn"
                      disabled={busy}
                      onClick={() => stopAsking(`set_role:${account.username}`)}
                    >
                      Keep {roleName(account.role)}
                    </button>
                  </div>
                </div>
              ) : null}
              {editable && asking === `remove:${account.username}` ? (
                <div className="banner confirm account-ask">
                  <strong>
                    Remove the account of {account.name} ({account.username})?
                  </strong>
                  <ul>
                    {removeFacts(account).map((fact) => (
                      <li key={fact}>{fact}</li>
                    ))}
                  </ul>
                  <div className="value-line">
                    <button
                      type="button"
                      className="btn"
                      autoFocus
                      disabled={busy}
                      onClick={() => stopAsking(`remove:${account.username}`)}
                    >
                      Keep the account
                    </button>
                    <button
                      type="button"
                      className="btn danger apart"
                      disabled={busy}
                      onClick={() => void run(() => changeAccount(account.username, "remove"))}
                    >
                      Remove {account.username} for good
                    </button>
                  </div>
                </div>
              ) : null}
            </li>
          );
        })}
      </ul>
      {list.removed && list.removed.length > 0 ? (
        <details className="removed-accounts">
          <summary>
            {list.removed.length === 1
              ? "1 removed account"
              : `${list.removed.length} removed accounts`}
          </summary>
          <p className="findings-note">
            Kept so a name in a change log can be traced to one person. They cannot sign in, and
            their usernames are not given out again.
          </p>
          <ul>
            {list.removed.map((account) => (
              <li key={account.username}>
                <span>{account.username}</span>
                {removedLine(account)}
              </li>
            ))}
          </ul>
        </details>
      ) : null}
      {editable ? (
        <form className="account-form" onSubmit={add}>
          <label>
            Username
            <input value={username} maxLength={32} onChange={(e) => setUsername(e.target.value)} />
          </label>
          <label>
            Name
            <input value={name} maxLength={80} onChange={(e) => setName(e.target.value)} />
          </label>
          <label>
            Role
            <select value={role} onChange={(e) => setRole(e.target.value)}>
              {(list.roles ?? ["adjuster", "clinician", "admin"]).map((item) => (
                <option key={item} value={item}>
                  {roleName(item)}
                </option>
              ))}
            </select>
          </label>
          <button type="submit" className="btn" disabled={busy || username.trim().length < 3}>
            Add account
          </button>
        </form>
      ) : null}
    </section>
  );
}

const LABELS: Record<AccountAction, string> = {
  reset_password: "New password",
  reset_code: "New code secret",
  disable: "Turn off",
  enable: "Turn on",
  all_patients: "See all patients",
  assigned_only: "Assigned patients only",
  set_role: "Change role",
  remove: "Remove account",
};
