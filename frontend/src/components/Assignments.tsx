import { useEffect, useRef, useState } from "react";
import { changeAssignments, findAssignments } from "../api";
import type { AssignablePerson, AssignmentList, AssignmentRow } from "../api";
import { roleName } from "../lib/profile";

// "Noor Nurse (Clinical reviewer)", or the username when the account is gone.
export function personLabel(username: string, people: AssignablePerson[]): string {
  const person = people.find((item) => item.username === username);
  return person ? `${person.name} (${roleName(person.role)})` : username;
}

// "Record SYN-1 · born 1960-01-02 · 2 packets"
export function rowFacts(row: AssignmentRow): string {
  const facts: string[] = [];
  if (row.record_number) facts.push(`Record ${row.record_number}`);
  if (row.date_of_birth) facts.push(`born ${row.date_of_birth}`);
  facts.push(`${row.packets} ${row.packets === 1 ? "packet" : "packets"}`);
  return facts.join(" · ");
}

// Who sees this patient, in one sentence.
export function assignedLine(row: AssignmentRow, people: AssignablePerson[]): string {
  const whole = row.people.map((name) => personLabel(name, people));
  const part = Object.entries(row.packet_people).map(
    ([name, count]) => `${personLabel(name, people)} for ${count} of ${row.packets} packets`,
  );
  const all = [...whole, ...part];
  return all.length ? `Assigned to ${all.join(", ")}` : "Nobody is assigned";
}

// "12 of 40 patients not assigned"
export function unassignedLine(list: Pick<AssignmentList, "total" | "unassigned">): string {
  if (list.total === 0) return "No patients yet";
  if (list.unassigned === 0) return `All ${list.total} assigned`;
  return `${list.unassigned} of ${list.total} not assigned`;
}

// The admin's screen for who sees which patient. A nurse, doctor or adjuster
// sees only the patients assigned to them here.
export function Assignments() {
  const [list, setList] = useState<AssignmentList | null>(null);
  const [q, setQ] = useState("");
  const [onlyUnassigned, setOnlyUnassigned] = useState(false);
  const [person, setPerson] = useState("");
  const [failure, setFailure] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // The assign-everyone button waits for a second click.
  const [asking, setAsking] = useState(false);
  const [missing, setMissing] = useState(false);
  const asked = useRef(0);

  async function load(search = { q, unassigned: onlyUnassigned }) {
    const turn = ++asked.current;
    try {
      const found = await findAssignments(search);
      // An answer to an older search is dropped.
      if (turn === asked.current) setList(found);
    } catch (err) {
      if (turn !== asked.current) return;
      if (list === null) setMissing(true);
      else setFailure(`The list could not be refreshed. ${err instanceof Error ? err.message : ""}`);
    }
  }

  useEffect(() => {
    // Wait for a pause in typing before asking.
    const timer = window.setTimeout(() => void load({ q, unassigned: onlyUnassigned }), 250);
    setAsking(false);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [q, onlyUnassigned]);

  async function run(work: () => Promise<unknown>, said: string, notSaved: string) {
    setBusy(true);
    setFailure(null);
    setDone(null);
    setAsking(false);
    try {
      await work();
      setDone(said);
      await load();
    } catch (err) {
      setFailure(`${notSaved} ${err instanceof Error ? err.message : ""} Nothing was changed.`);
    } finally {
      setBusy(false);
    }
  }

  // An older server has no assignments. The rest of the admin's page still shows.
  if (missing || !list) return null;
  const people = list.people;
  const chosen = people.find((item) => item.username === person);
  const filtered = q.trim() !== "" || onlyUnassigned;
  const showAll = () => {
    setQ("");
    setOnlyUnassigned(false);
  };

  return (
    <section className="findings accounts assignments" aria-labelledby="assignments-title">
      <div className="med-head">
        <h3 id="assignments-title">Who sees which patient</h3>
        <span className={list.unassigned ? "pill warn" : "pill ok"}>{unassignedLine(list)}</span>
      </div>
      <p className="findings-note">
        A nurse, a doctor or an adjuster sees only the patients assigned to them here, and a packet
        they added themselves. An admin sees every patient. Each change is written to the access log.
      </p>
      {failure ? <div className="banner bad" role="alert">{failure}</div> : null}
      {done ? <div className="banner" role="status">{done}</div> : null}
      <div className="account-form">
        <label>
          Find a patient
          <input
            type="search"
            value={q}
            maxLength={120}
            placeholder="Name, record number or birth date"
            onChange={(event) => setQ(event.target.value)}
          />
        </label>
        <label>
          Person to assign
          <select value={person} onChange={(event) => { setPerson(event.target.value); setAsking(false); }}>
            <option value="">Choose a person</option>
            {people.map((item) => (
              <option key={item.username} value={item.username}>
                {item.name}, {roleName(item.role)}, {item.patients}{" "}
                {item.patients === 1 ? "patient" : "patients"}
                {item.sees_all ? " (sees all patients)" : ""}
              </option>
            ))}
          </select>
        </label>
        <label className="check-line">
          <input
            type="checkbox"
            checked={onlyUnassigned}
            onChange={(event) => setOnlyUnassigned(event.target.checked)}
          />
          Only patients nobody is assigned to
        </label>
        {chosen && list.found > 1 ? (
          <button
            type="button"
            className={asking ? "btn" : "btn quiet"}
            disabled={busy}
            onClick={() =>
              asking
                ? void run(
                    () =>
                      changeAssignments(chosen.username, "assign", {
                        everyone_found: true,
                        q,
                        unassigned: onlyUnassigned,
                      }),
                    `${list.found} patients assigned to ${chosen.name}.`,
                    `The ${list.found} patients were not assigned to ${chosen.name}.`,
                  )
                : setAsking(true)
            }
          >
            {asking
              ? `Assign ${list.found} patients to ${chosen.name}? Click again`
              : `Assign all ${list.found} ${filtered ? "found" : "patients"} to ${chosen.name}`}
          </button>
        ) : null}
        {people.length === 0 ? (
          <p className="findings-note">
            There is no nurse, doctor or adjuster account to assign to yet. Add one under Accounts.
          </p>
        ) : null}
      </div>
      <p className="findings-note" role="status">
        {list.found === 0
          ? onlyUnassigned && q.trim() === ""
            ? "Every patient is assigned to someone. "
            : "No patient matches. "
          : list.found > list.rows.length
            ? `Showing the first ${list.rows.length} of ${list.found}. Search to find the others. `
            : filtered
              ? `${list.found} of ${list.total} patients shown. `
              : ""}
        {filtered ? (
          <button type="button" className="text-btn" onClick={showAll}>
            Show all patients
          </button>
        ) : null}
      </p>
      <ul>
        {list.rows.map((row) => {
          const shown = row.name || `No name read: ${row.title || "packet"}`;
          const mine = chosen ? row.people.includes(chosen.username) : false;
          return (
            <li key={row.id}>
              <strong className="assign-name">{shown}</strong>
              <span>{rowFacts(row)}</span>
              <div>{assignedLine(row, people)}</div>
              <div className="value-line">
                {chosen && !mine ? (
                  <button
                    type="button"
                    className="btn"
                    disabled={busy}
                    onClick={() =>
                      void run(
                        () => changeAssignments(chosen.username, "assign", { ids: [row.id] }),
                        `${shown} assigned to ${chosen.name}.`,
                        `${shown} was not assigned to ${chosen.name}.`,
                      )
                    }
                  >
                    Assign to {chosen.name}
                  </button>
                ) : null}
                {[...row.people, ...Object.keys(row.packet_people)].map((name) => (
                  <button
                    key={name}
                    type="button"
                    className="btn quiet"
                    disabled={busy}
                    onClick={() =>
                      void run(
                        () => changeAssignments(name, "unassign", { ids: [row.id] }),
                        `${personLabel(name, people)} no longer sees ${shown}.`,
                        `${personLabel(name, people)} was not taken off ${shown}.`,
                      )
                    }
                  >
                    Take off {people.find((item) => item.username === name)?.name || name}
                  </button>
                ))}
              </div>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
