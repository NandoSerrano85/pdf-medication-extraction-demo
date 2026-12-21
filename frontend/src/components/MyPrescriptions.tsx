import { useEffect, useState } from "react";
import { fetchMyPrescriptions } from "../api";
import { formatDate } from "../lib/format";
import { plainWritten } from "../lib/people";
import type { CaseSummary, MyPrescription, MyPrescriptions as Listed } from "../types";
import { PrescriberAnswer, type OnPrescription } from "./PrescriberAnswer";
import { tallMan } from "../lib/tallMan";

// "3 to answer, 2 answered", for the pill at the top of the list.
export function answerCount(open: number, total: number): string {
  if (total === 0) return "None found";
  if (open === 0) return `All ${total} answered`;
  return `${open} to answer${total > open ? `, ${total - open} answered` : ""}`;
}

// Orders still waiting for the doctor come first, packet by packet.
export function byPacket(rows: MyPrescription[]): { title: string; rows: MyPrescription[] }[] {
  const groups = new Map<string, { title: string; rows: MyPrescription[] }>();
  for (const row of rows) {
    const group = groups.get(row.case_id) || { title: row.case_title, rows: [] };
    group.rows.push(row);
    groups.set(row.case_id, group);
  }
  const open = (group: { rows: MyPrescription[] }) =>
    group.rows.some((row) => row.standing === "open") ? 0 : 1;
  return [...groups.values()].sort((a, b) => open(a) - open(b));
}

export interface PersonOrders {
  key: string;
  // Null when the packet names nobody. It is never guessed.
  name: string | null;
  date_of_birth: string | null;
  open: number;
  packets: { title: string; rows: MyPrescription[] }[];
}

// The same orders under the patient they are for, so the patient's name is
// always beside the order being answered. Two packets that name nobody are
// two groups: they are not known to be about one person.
export function byPerson(
  rows: MyPrescription[],
  cases: Pick<CaseSummary, "case_id" | "patient">[],
): PersonOrders[] {
  const patients = new Map(cases.map((item) => [item.case_id, item.patient]));
  const groups = new Map<string, PersonOrders>();
  for (const packet of byPacket(rows)) {
    const caseId = packet.rows[0].case_id;
    const patient = patients.get(caseId);
    const key = patient?.key || `unnamed:${caseId}`;
    const group = groups.get(key) || {
      key,
      name: patient?.name || null,
      date_of_birth: patient?.date_of_birth || null,
      open: 0,
      packets: [],
    };
    group.open += packet.rows.filter((row) => row.standing === "open").length;
    group.packets.push(packet);
    groups.set(key, group);
  }
  return [...groups.values()].sort((a, b) => (a.open ? 0 : 1) - (b.open ? 0 : 1));
}

// "6 orders name you, 2 to answer", beside the patient's name.
export function personLine(group: PersonOrders): string {
  const total = group.packets.reduce((sum, packet) => sum + packet.rows.length, 0);
  const named = `${total} ${total === 1 ? "order names" : "orders name"} you`;
  if (group.open === 0) return `${named}, all answered`;
  return `${named}, ${group.open} to answer`;
}

export function orderLine(row: MyPrescription): string {
  const started = row.start_date ? `started ${formatDate(row.start_date)}` : "";
  return [row.dose, row.frequency, started].filter(Boolean).join(" · ");
}

interface Loaded {
  listed: Listed | null;
  failure: string | null;
}

// The doctor's own orders across every packet. Read again when the key
// changes, which is whenever an answer is saved.
export function useMyPrescriptions(refreshKey: string, enabled: boolean): Loaded {
  const [listed, setListed] = useState<Listed | null>(null);
  const [failure, setFailure] = useState<string | null>(null);

  useEffect(() => {
    if (!enabled) return;
    let cancel = false;
    fetchMyPrescriptions()
      .then((next) => {
        if (cancel) return;
        setListed(next);
        setFailure(null);
      })
      .catch((err: Error) => {
        if (!cancel) setFailure(err.message);
      });
    return () => {
      cancel = true;
    };
  }, [refreshKey, enabled]);

  return { listed, failure };
}

interface Props extends Loaded {
  // Every packet in the list, for the patient each order belongs to.
  cases: CaseSummary[];
  onOpen: (row: MyPrescription) => void;
  onAnswer: (caseId: string, ...rest: Parameters<OnPrescription>) => Promise<void>;
}

// Shown on Home, never inside a packet: these orders belong to many
// patients, so each group is headed by its own patient's name.
export function MyPrescriptions({ listed, failure, cases, onOpen, onAnswer }: Props) {
  if (failure && !listed) {
    return (
      <section className="home-card">
        <div className="banner bad" role="alert">Your prescriptions could not be loaded. {failure}</div>
      </section>
    );
  }
  if (!listed) return <section className="home-card"><p>Loading your prescriptions…</p></section>;
  const rows = listed.prescriptions;
  return (
    <section className="home-card my-orders">
      <div className="med-head">
        <h3>My prescriptions</h3>
        <span className={listed.open ? "pill warn" : "pill ok"}>
          {answerCount(listed.open, rows.length)}
        </span>
      </div>
      <p className="findings-note">
        Every medication, in any packet, that names {listed.names.join(" or ")} as prescriber. Say
        whether you wrote each one. A dispute is shown to everyone on the packet.
      </p>
      {rows.length === 0 ? <p className="home-empty">No packet names you as prescriber.</p> : null}
      {byPerson(rows, cases).map((person) => (
        <section key={person.key} className="my-person">
          <header>
            <h4>{person.name || "Patient not named on the packet"}</h4>
            <p>
              {[
                person.date_of_birth ? `Born ${plainWritten(person.date_of_birth)}` : null,
                personLine(person),
              ]
                .filter(Boolean)
                .join(" · ")}
            </p>
          </header>
          {person.packets.map((group) => (
            <div key={group.rows[0].case_id} className="my-packet">
              <h5>{group.title}</h5>
              {group.rows.map((row) => (
                <article key={row.medication_id} className="med-card">
                  <div className="med-head">
                    <button
                      type="button"
                      className="med-summary"
                      title="Open this medication on its page"
                      onClick={() => onOpen(row)}
                    >
                      <strong>{tallMan(row.medication_name)}</strong>
                      <span>{orderLine(row) || "No dose read"}</span>
                    </button>
                    {row.page ? <span className="page-note">Page {row.page}</span> : null}
                  </div>
                  {row.unreviewed ? (
                    <p className="event-meta">A reviewer has not finished checking these values.</p>
                  ) : null}
                  <PrescriberAnswer
                    answer={row}
                    onAnswer={(medicationId, action, note) =>
                      onAnswer(row.case_id, medicationId, action, note)
                    }
                  />
                </article>
              ))}
            </div>
          ))}
        </section>
      ))}
    </section>
  );
}
