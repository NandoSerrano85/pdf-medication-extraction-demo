import { useEffect, useState } from "react";
import { fetchAccessLog } from "../api";
import { Accounts } from "./Accounts";
import { Assignments } from "./Assignments";
import { Backups } from "./Backups";
import { roleName } from "../lib/profile";
import type { AccessEntry } from "../types";

export function describeAccess(entry: AccessEntry): string {
  const who = entry.user || "unknown";
  const where = entry.case_id ? ` ${entry.case_id}` : "";
  const from = entry.addr ? ` from ${entry.addr}` : "";
  switch (entry.action) {
    case "login":
      return entry.detail === "recovery code"
        ? `${who} signed in with a recovery code${from}`
        : `${who} signed in${from}`;
    case "logout":
      return entry.detail === "idle"
        ? `${who} was signed out after no activity`
        : `${who} signed out`;
    case "login_failed":
      return entry.detail
        ? `failed sign-in as ${who} (${entry.detail})${from}`
        : `failed sign-in as ${who}${from}`;
    case "view_accounts":
      return `${who} read the list of accounts`;
    case "account_added":
      return `${who} added the account ${entry.detail}`;
    case "account_password_reset":
      return `${who} made a new password for ${entry.detail}`;
    case "account_code_reset":
      return `${who} made a new sign-in code secret for ${entry.detail}`;
    case "account_disabled":
      return `${who} turned off the account ${entry.detail}`;
    case "account_enabled":
      return `${who} turned on the account ${entry.detail}`;
    case "account_role_changed": {
      const [target, role] = (entry.detail || "").split(": ");
      return `${who} changed the role of ${target} to ${roleName(role || "")}`;
    }
    case "account_removed":
      return `${who} removed the account ${entry.detail}`;
    case "recovery_codes_made":
      return `${who} made new recovery codes for their own sign-in`;
    case "recovery_codes_refused":
      return `${who} tried to make recovery codes and was refused`;
    case "account_sees_all":
      return `${who} let ${entry.detail} see all patients`;
    case "account_assigned_only":
      return `${who} limited ${entry.detail} to assigned patients`;
    case "view_assignments":
      return `${who} read who sees which patient`;
    case "patient_assigned":
      return where
        ? `${who} assigned the patient of${where} to ${entry.detail}`
        : `${who} assigned patients to ${entry.detail}`;
    case "patient_unassigned":
      return where
        ? `${who} took ${entry.detail} off the patient of${where}`
        : `${who} took patients off ${entry.detail}`;
    case "password_changed":
      return `${who} changed their own password`;
    case "password_change_refused":
      return `${who} tried to change their password and was refused`;
    case "login_locked":
      return `sign-in refused for ${who}, too many failures${from}`;
    case "sessions_ended":
      return `open sessions were ended for ${entry.detail || "everyone"}`;
    case "view_access_log":
      return `${who} read the access log`;
    case "locate":
      return `${who} looked up a value on${where} page ${entry.page}`;
    case "ask":
      return `${who} asked a question about${where}`;
    case "denied":
      return entry.detail === "not assigned"
        ? `${who} was refused${where}: the patient is not assigned to them`
        : `${who} was refused (${entry.detail || "no permission"})`;
    case "view_prescriptions":
      return `${who} opened their own prescriptions (${entry.detail || "none listed"})`;
    case "view_case":
      return `${who} opened${where}`;
    case "view_page":
      return `${who} viewed${where} page ${entry.page}`;
    case "send":
      return `${who} sent the ${entry.detail || "hand-off"} list of${where} outward`;
    case "send_failed":
      return `${who} tried to send the ${entry.detail || "hand-off"} list of${where} outward, and it was not sent`;
    case "export":
      return entry.detail === "review record"
        ? `${who} downloaded the review record for${where}`
        : `${who} downloaded the ${entry.detail || "hand-off"} list for${where}`;
    case "copy":
      return `${who} copied the ${entry.detail || "hand-off"} list for${where}`;
    default:
      return `${who} ${entry.action}${where}`;
  }
}

export function AccessLog({ refreshKey, me }: { refreshKey: string | null; me?: string }) {
  const [entries, setEntries] = useState<AccessEntry[]>([]);
  const [failure, setFailure] = useState<string | null>(null);

  useEffect(() => {
    let cancel = false;
    fetchAccessLog()
      .then((rows) => {
        if (!cancel) setEntries(rows);
      })
      .catch((err: Error) => {
        if (!cancel) setFailure(err.message);
      });
    return () => {
      cancel = true;
    };
  }, [refreshKey]);

  return (
    <>
      {me ? <Backups /> : null}
      {me ? <Assignments /> : null}
      {me ? <Accounts me={me} /> : null}
      <section className="findings access-log">
        <div className="med-head">
          <h3>Access log</h3>
          <span className="pill">{entries.length} most recent</span>
        </div>
        <p className="findings-note">
          Sign-ins with the address they came from, refusals, every case, page and highlight view,
          and each time this log is read. Visible to the admin role only.
        </p>
        {failure ? <div className="banner bad" role="alert">{failure}</div> : null}
        <ul>
          {entries
            .slice()
            .reverse()
            .slice(0, 60)
            .map((entry, index) => (
              <li key={`${entry.ts}-${index}`}>
                <span>{entry.ts.replace("T", " ").replace("+00:00", " UTC")}</span>
                {describeAccess(entry)}
              </li>
            ))}
        </ul>
      </section>
    </>
  );
}
