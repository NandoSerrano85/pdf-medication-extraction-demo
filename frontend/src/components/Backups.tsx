import { useEffect, useState } from "react";
import { fetchBackups } from "../api";

export interface BackupRun {
  when: string;
  ok: boolean;
  file: string | null;
  bytes: number | null;
  copied_off: boolean;
  removed: number | null;
  note: string | null;
}

export interface RestoreTest {
  when: string;
  by: string | null;
  backup: string | null;
  passed: boolean;
  result: string | null;
}

export interface BackupStatus {
  // False where no backup records reach the app, such as a local demo.
  reported: boolean;
  problems: string[];
  late_after_hours?: number;
  test_every_days?: number;
  last_good?: {
    when: string;
    hours_ago: number;
    file: string | null;
    copied_off: boolean;
    kept: string | null;
  } | null;
  last_test?: { when: string; by: string | null; days_ago: number } | null;
  runs?: BackupRun[];
  tests?: RestoreTest[];
}

// "Dec 18, 2026, 2:30 AM" in the reader's own time zone.
export function whenText(iso: string, timeZone?: string): string {
  const moment = new Date(iso);
  if (Number.isNaN(moment.getTime())) return iso;
  return moment.toLocaleString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
    hour: "numeric",
    minute: "2-digit",
    timeZone,
  });
}

export function dayText(iso: string, timeZone?: string): string {
  const moment = new Date(iso);
  if (Number.isNaN(moment.getTime())) return iso;
  return moment.toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
    timeZone,
  });
}

export function agoText(hours: number): string {
  if (hours < 1) return "less than an hour ago";
  if (hours < 48) return `${hours} ${hours === 1 ? "hour" : "hours"} ago`;
  return `${Math.floor(hours / 24)} days ago`;
}

export function sizeText(bytes: number | null): string {
  if (bytes === null) return "size not recorded";
  if (bytes < 1024) return `${bytes} bytes`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 ** 3) return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
  return `${(bytes / 1024 ** 3).toFixed(1)} GB`;
}

// The line beside the heading. Words and a mark, never color alone.
export function stateLine(status: BackupStatus): string {
  const count = status.problems.length;
  if (count === 0) return "✓ On schedule, nothing to do";
  return `! ${count} ${count === 1 ? "thing needs" : "things need"} you`;
}

// The day the next restore test is due by, from the last one that passed.
export function nextTestDue(status: BackupStatus, timeZone?: string): string | null {
  if (!status.last_test || !status.test_every_days) return null;
  const last = new Date(status.last_test.when);
  if (Number.isNaN(last.getTime())) return null;
  const due = new Date(last.getTime() + status.test_every_days * 24 * 60 * 60 * 1000);
  return dayText(due.toISOString(), timeZone);
}

export function runLine(run: BackupRun): string {
  if (!run.ok) return `Failed: ${run.note || "no reason recorded"}`;
  const copied = run.copied_off ? "copied to the second volume" : "NOT copied to the second volume";
  const removed =
    run.removed === null
      ? ""
      : `, ${run.removed} old ${run.removed === 1 ? "backup" : "backups"} removed`;
  return `Made, ${sizeText(run.bytes)}, ${copied}${removed}`;
}

// The admin's view of backups. The server only reports here: backups are
// made, copied and tested by scripts on the machine, outside the app.
// With ``alertOnly`` it is one line at the top of the admin's home, shown
// only when something needs them, that jumps to the full panel below.
export function Backups({ alertOnly = false }: { alertOnly?: boolean }) {
  const [status, setStatus] = useState<BackupStatus | null>(null);
  const [failure, setFailure] = useState<string | null>(null);

  useEffect(() => {
    let cancel = false;
    fetchBackups()
      .then((next) => {
        if (!cancel) setStatus(next);
      })
      .catch((err: Error) => {
        if (!cancel) setFailure(err.message || "The backup status did not load.");
      });
    return () => {
      cancel = true;
    };
  }, []);

  if (alertOnly) {
    if (!status?.reported || status.problems.length === 0) return null;
    const count = status.problems.length;
    return (
      <div className="banner backup-alert" role="alert">
        <strong>
          Backups: {count} {count === 1 ? "thing needs" : "things need"} you.
        </strong>{" "}
        {status.problems[0]} <a href="#backups">See backups</a>
      </div>
    );
  }
  if (failure) {
    return (
      <section className="findings backups">
        <div className="med-head">
          <h3>Backups</h3>
        </div>
        <div className="banner bad" role="alert">
          The backup status did not load ({failure}). Reload the page to try again.
        </div>
      </section>
    );
  }
  // Nothing is claimed where no backup records reach the app.
  if (!status || !status.reported) return null;
  const runs = status.runs ?? [];
  const tests = status.tests ?? [];
  const due = nextTestDue(status);

  return (
    <section className="findings backups" id="backups">
      <div className="med-head">
        <h3>Backups</h3>
        <span className={status.problems.length ? "backup-state attention" : "backup-state"}>
          {stateLine(status)}
        </span>
      </div>
      {status.problems.length ? (
        <div className="banner" role="alert">
          <strong>Needs you, as the admin</strong>
          <ul>
            {status.problems.map((problem) => (
              <li key={problem}>{problem}</li>
            ))}
          </ul>
        </div>
      ) : null}
      <dl className="backup-facts">
        <div>
          <dt>Last good backup</dt>
          <dd>
            {status.last_good
              ? `${whenText(status.last_good.when)} (${agoText(status.last_good.hours_ago)}), ${
                  status.last_good.copied_off
                    ? "copied to the second volume"
                    : "not copied to the second volume"
                }`
              : "None recorded"}
          </dd>
        </div>
        <div>
          <dt>How long backups are kept</dt>
          <dd>{status.last_good?.kept?.replace(/^kept /, "") || "Not recorded"}</dd>
        </div>
        <div>
          <dt>Last restore test that passed</dt>
          <dd>
            {status.last_test
              ? `${dayText(status.last_test.when)} by ${status.last_test.by || "someone not recorded"}${
                  due ? `. Next one due by ${due}` : ""
                }`
              : "None yet"}
          </dd>
        </div>
      </dl>
      <details>
        <summary>How to run the restore test</summary>
        <p className="findings-note">
          You run this every {status.test_every_days} days, on the server, with the backup key
          that is kept off the server. It opens a backup and checks it can be read. It changes
          nothing in this system, and the result shows here afterwards.
        </p>
        <code className="backup-command">scripts/restore_test.sh BACKUP_FILE BACKUP_KEY_FILE</code>
      </details>
      <details>
        <summary>
          Last {runs.length} backup {runs.length === 1 ? "run" : "runs"}
          {tests.length ? ` and ${tests.length} restore ${tests.length === 1 ? "test" : "tests"}` : ""}
        </summary>
        {runs.length === 0 ? <p className="findings-note">No backup run is recorded.</p> : null}
        <ul className="backup-runs">
          {runs.map((run) => (
            <li key={`run-${run.when}`}>
              <span>{whenText(run.when)}</span>
              {runLine(run)}
            </li>
          ))}
          {tests.map((test) => (
            <li key={`test-${test.when}`}>
              <span>{whenText(test.when)}</span>
              Restore test by {test.by || "someone not recorded"}:{" "}
              {test.passed ? "passed" : test.result || "did not pass"}
            </li>
          ))}
        </ul>
      </details>
    </section>
  );
}
