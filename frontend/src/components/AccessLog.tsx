import { useEffect, useState } from "react";
import { fetchAccessLog } from "../api";
import type { AccessEntry } from "../types";

export function describeAccess(entry: AccessEntry): string {
  const who = entry.user || "unknown";
  const where = entry.case_id ? ` ${entry.case_id}` : "";
  switch (entry.action) {
    case "login":
      return `${who} signed in`;
    case "logout":
      return `${who} signed out`;
    case "login_failed":
      return `failed sign-in as ${who}`;
    case "login_locked":
      return `sign-in refused for ${who}, too many failures`;
    case "denied":
      return `${who} was refused (${entry.detail || "no permission"})`;
    case "view_case":
      return `${who} opened${where}`;
    case "view_page":
      return `${who} viewed${where} page ${entry.page}`;
    case "export":
      return `${who} downloaded the ${entry.detail || "hand-off"} list for${where}`;
    case "copy":
      return `${who} copied the ${entry.detail || "hand-off"} list for${where}`;
    default:
      return `${who} ${entry.action}${where}`;
  }
}

export function AccessLog({ refreshKey }: { refreshKey: string | null }) {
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
    <section className="findings access-log">
      <div className="med-head">
        <h3>Access log</h3>
        <span className="pill">{entries.length} most recent</span>
      </div>
      <p className="findings-note">
        Sign-ins, refusals, every case and page view, and every list downloaded or copied. Visible
        to the admin role only.
      </p>
      {failure ? <div className="banner bad">{failure}</div> : null}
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
  );
}
