import { useEffect, useRef, useState } from "react";
import { findPatientRecords, type PatientRecordAction } from "../api";
import { formatWhen } from "../lib/format";
import { plainWritten } from "../lib/people";
import type { PatientRecordChange, PatientRecordRow, PatientRecordView } from "../types";

export type OnPatientRecord = (
  action: PatientRecordAction,
  target?: { other?: string; change?: string },
) => Promise<void>;

function packetCount(count: number): string {
  return `${count} ${count === 1 ? "packet" : "packets"}`;
}

// "Born 03/04/1961 · Record number MRN 4411 · 2 packets", with what is known.
export function recordLine(row: PatientRecordRow): string {
  return [
    row.date_of_birth ? `Born ${plainWritten(row.date_of_birth)}` : "No date of birth",
    row.record_numbers.length > 0
      ? `Record number ${row.record_numbers.join(", ")}`
      : "No record number",
    packetCount(row.packets),
  ].join(" · ");
}

// What a merge will do, said before it is done.
export function mergeQuestion(row: PatientRecordRow, own: PatientRecordView): string {
  const total = packetCount(row.packets + own.packets);
  return (
    `Merge ${row.name || "this record"} (${packetCount(row.packets)}) into ` +
    `${own.name || "this patient"}? They become one patient with ${total}. ` +
    "Anyone assigned to either will see all of them. You can undo this."
  );
}

// "Nina Nurse, Dec 19, 2:05 PM"
export function changeLine(change: PatientRecordChange): string {
  return `${change.by_name || change.by}, ${formatWhen(change.at)}`;
}

const DONE: Record<PatientRecordAction, string> = {
  merge: "The records are merged.",
  split: "This packet now has a record of its own.",
  place: "The packet is in that record.",
  apart: "Noted. These two will not be offered again.",
  undo: "Undone.",
};

const NOT_DONE: Record<PatientRecordAction, string> = {
  merge: "The records were not merged.",
  split: "The packet was not moved.",
  place: "The packet was not moved.",
  apart: "Your answer was not saved.",
  undo: "The change was not undone.",
};

// The patient record this packet is in: one record per patient, whatever
// name each packet wrote. Records that may be the same person are offered
// here, a wrong match can be taken apart, and every change has Undo.
export function PatientRecord({
  view,
  hasName,
  onChange,
}: {
  view: PatientRecordView;
  // Whether a name was read from this packet.
  hasName: boolean;
  onChange: OnPatientRecord;
}) {
  const [asking, setAsking] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [finding, setFinding] = useState(false);
  const [typed, setTyped] = useState("");
  const [results, setResults] = useState<{ rows: PatientRecordRow[]; found: number } | null>(null);
  const [searching, setSearching] = useState(false);
  const section = useRef<HTMLElement>(null);
  const running = useRef(false);
  const searchBox = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (finding) searchBox.current?.focus();
  }, [finding]);

  async function run(action: PatientRecordAction, target?: { other?: string; change?: string }) {
    // A quick second click must not send the change twice.
    if (running.current) return;
    running.current = true;
    setBusy(true);
    setFailure(null);
    setDone(null);
    try {
      await onChange(action, target);
      setAsking(null);
      setFinding(false);
      setResults(null);
      setTyped("");
      setDone(DONE[action]);
      // The pressed button is gone. Focus stays in this box.
      requestAnimationFrame(() => section.current?.focus());
    } catch (err) {
      const why = err instanceof Error ? err.message : "";
      setFailure(`${NOT_DONE[action]} ${why || "Try again."}`);
    } finally {
      running.current = false;
      setBusy(false);
    }
  }

  async function search() {
    const q = typed.trim();
    if (q.length < 2 || searching) return;
    setSearching(true);
    setFailure(null);
    try {
      const found = await findPatientRecords(q);
      setResults({ ...found, rows: found.rows.filter((row) => row.id !== view.id) });
    } catch (err) {
      const why = err instanceof Error ? err.message : "";
      setFailure(`The search did not run. ${why || "Try again."}`);
    } finally {
      setSearching(false);
    }
  }

  // One other record, with what can be done about it.
  function row(item: PatientRecordRow, offered: boolean) {
    const joining = view.id ? "merge" : "place";
    const open = asking === item.id;
    return (
      <li key={item.id} className={offered ? "record-row offered" : "record-row"}>
        <strong>{item.name || "No name"}</strong>
        <span>{recordLine(item)}</span>
        {item.why ? <span className="record-why">{item.why}.</span> : null}
        {open ? (
          <div className="record-ask" role="group" aria-label="Merge these records">
            <p>
              {view.id
                ? mergeQuestion(item, view)
                : `Put this packet in the record of ${item.name || "this patient"}? You can undo this.`}
            </p>
            <button
              type="button"
              className="btn primary"
              disabled={busy}
              onClick={() => run(joining, { other: item.id })}
            >
              {view.id ? "Merge records" : "Put packet here"}
            </button>
            <button type="button" className="btn" disabled={busy} onClick={() => setAsking(null)}>
              Cancel
            </button>
          </div>
        ) : (
          <div className="record-actions">
            <button type="button" className="btn" disabled={busy} onClick={() => setAsking(item.id)}>
              {view.id ? "Same person, merge" : "Put packet here"}
            </button>
            {offered ? (
              <button
                type="button"
                className="btn"
                disabled={busy}
                onClick={() => run("apart", { other: item.id })}
              >
                Different people
              </button>
            ) : null}
          </div>
        )}
      </li>
    );
  }

  const can = view.can_change;
  const offered = can ? view.suggestions : [];
  if (!can && view.changes.length === 0 && !view.placed) return null;

  return (
    <section className="patient-record" aria-label="Patient record" ref={section} tabIndex={-1}>
      <h2>Patient record</h2>
      {offered.length > 0 ? (
        <>
          <p className="record-flag">
            <span aria-hidden="true">! </span>
            {offered.length === 1
              ? "Another record may be the same person"
              : `${offered.length} other records may be the same person`}
          </p>
          <ul>{offered.map((item) => row(item, true))}</ul>
        </>
      ) : null}
      {view.id ? (
        <p className="record-note">
          {view.packets > 1
            ? `${packetCount(view.packets)} are in this patient's record.`
            : "This packet is the only one in this patient's record."}
          {view.placed ? " A person put this packet here." : ""}
        </p>
      ) : (
        <p className="record-note">
          {hasName
            ? "This packet is not in a patient record yet."
            : "No name was read, so this packet is in no patient record. You can put it in one."}
        </p>
      )}
      {view.changes.length > 0 ? (
        <ul className="record-changes">
          {view.changes.map((change) => (
            <li key={change.id}>
              <span>{change.text}.</span>
              <span className="record-why">{changeLine(change)}</span>
              {can ? (
                <button
                  type="button"
                  className="btn"
                  disabled={busy}
                  onClick={() => run("undo", { change: change.id })}
                >
                  Undo {change.kind === "merge" ? "merge" : change.kind === "apart" ? "answer" : "move"}
                </button>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
      {can && view.id && view.packets > 1 ? (
        asking === "split" ? (
          <div className="record-ask" role="group" aria-label="Move this packet out">
            <p>
              Move this packet out of {view.name || "this patient"}'s record? It gets a record of
              its own, and the two are noted as different people. You can undo this.
            </p>
            <button type="button" className="btn primary" disabled={busy} onClick={() => run("split")}>
              Move packet out
            </button>
            <button type="button" className="btn" disabled={busy} onClick={() => setAsking(null)}>
              Cancel
            </button>
          </div>
        ) : (
          <button type="button" className="btn quiet" disabled={busy} onClick={() => setAsking("split")}>
            This packet is another patient
          </button>
        )
      ) : null}
      {can ? (
        finding ? (
          <div className="record-find">
            <form
              onSubmit={(event) => {
                event.preventDefault();
                search();
              }}
            >
              <label className="named-field">
                <span>Name, date of birth or record number</span>
                <input
                  ref={searchBox}
                  value={typed}
                  maxLength={120}
                  autoComplete="off"
                  onChange={(event) => setTyped(event.target.value)}
                />
              </label>
              <button type="submit" className="btn" disabled={searching || typed.trim().length < 2}>
                {searching ? "Searching…" : "Search records"}
              </button>
              <button
                type="button"
                className="btn quiet"
                onClick={() => {
                  setFinding(false);
                  setResults(null);
                }}
              >
                Close search
              </button>
            </form>
            {results ? (
              results.rows.length > 0 ? (
                <>
                  <ul>{results.rows.map((item) => row(item, false))}</ul>
                  {results.found > results.rows.length + 1 ? (
                    <p className="record-note">
                      Showing the first {results.rows.length} of {results.found}. Add a date of
                      birth or record number to narrow it.
                    </p>
                  ) : null}
                </>
              ) : (
                <p className="record-note">
                  No other patient record you can see matches. Check the spelling, or try the
                  record number.
                </p>
              )
            ) : null}
          </div>
        ) : (
          <button type="button" className="btn quiet" disabled={busy} onClick={() => setFinding(true)}>
            {view.id ? "Find a record to merge" : "Find this patient's record"}
          </button>
        )
      ) : null}
      {done && !failure ? (
        <p className="record-done" role="status">
          {done}
        </p>
      ) : null}
      {failure ? (
        <p className="reasons" role="alert">
          {failure}
        </p>
      ) : null}
    </section>
  );
}
