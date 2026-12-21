import { useEffect, useState } from "react";
import { patientLabel, plainWritten, waitingOn } from "../lib/people";
import { filterPackets, packetStatus } from "../lib/review";
import type { PacketStatus } from "../lib/review";
import type { CaseSummary } from "../types";

// Rows drawn at once. A list of thousands is shown a step at a time.
export const STEP = 50;

const FILTERS: [PacketStatus | "all", string][] = [
  ["all", "All"],
  ["attention", "Needs attention"],
  ["ready", "Ready to confirm"],
  ["finished", "Finished"],
];

// "12 of 2,268 packets" while something narrows the list, "2,268 packets" when
// nothing does.
export function foundLine(found: number, total: number, narrowed: boolean): string {
  const count = (n: number) => `${n.toLocaleString("en-US")} ${n === 1 ? "packet" : "packets"}`;
  return narrowed ? `${found.toLocaleString("en-US")} of ${count(total)}` : count(total);
}

// Every packet, narrowed by the search box in the top bar and by status.
// "All" shows all of them.
export function Find({
  cases,
  query,
  show,
  loading,
  failed,
  onShow,
  onClear,
  onOpen,
}: {
  cases: CaseSummary[];
  query: string;
  show: PacketStatus | "all";
  loading: boolean;
  failed: boolean;
  onShow: (status: PacketStatus | "all") => void;
  // Back to everything: empties the search and chooses All.
  onClear: () => void;
  onOpen: (caseId: string) => void;
}) {
  const [shown, setShown] = useState(STEP);
  // A new search starts at the top of its results.
  useEffect(() => setShown(STEP), [query, show]);
  const listed = filterPackets(cases, query, show);
  const narrowed = query.trim() !== "" || show !== "all";
  const tally = (status: PacketStatus | "all") =>
    status === "all" ? cases.length : cases.filter((item) => packetStatus(item) === status).length;

  return (
    <div className="home find">
      <header className="home-head">
        <h2>Packets</h2>
      </header>
      <section className="home-card">
        <div className="med-head">
          <div className="screens find-filter" role="group" aria-label="Show packets">
            {FILTERS.map(([status, label]) => (
              <button
                key={status}
                type="button"
                aria-pressed={show === status}
                className={show === status ? "active" : ""}
                onClick={() => onShow(status)}
              >
                {label} {loading || failed ? "" : tally(status).toLocaleString("en-US")}
              </button>
            ))}
          </div>
        </div>
        {loading ? <p>Loading packets…</p> : null}
        {failed && !loading ? <p className="home-empty">The packets could not be loaded.</p> : null}
        {!loading && !failed ? (
          <p className="found-line" role="status">
            {foundLine(listed.length, cases.length, narrowed)}
            {query.trim() ? <> matching “{query.trim()}”</> : null}
            {narrowed ? (
              <>
                {" "}
                <button type="button" className="text-btn" onClick={onClear}>
                  Show all packets
                </button>
              </>
            ) : null}
          </p>
        ) : null}
        {!loading && !failed && listed.length === 0 ? (
          <p className="home-empty">{cases.length ? "No packet matches." : "There are no packets yet."}</p>
        ) : null}
        {listed.length ? (
          <table className="work-table">
            <thead>
              <tr>
                <th scope="col">Patient</th>
                <th scope="col">Doctor, insurer</th>
                <th scope="col">Waiting on</th>
              </tr>
            </thead>
            <tbody>
              {listed.slice(0, shown).map((item) => (
                <tr key={item.case_id}>
                  <th scope="row">
                    <button type="button" onClick={() => onOpen(item.case_id)}>
                      <strong>{patientLabel(item)}</strong>
                      <em>{item.title}</em>
                    </button>
                  </th>
                  <td className="links">
                    <span>{item.doctors.map((doctor) => doctor.name).join(", ") || "No doctor read"}</span>
                    {item.insurance.insurer ? <span>{plainWritten(item.insurance.insurer)}</span> : null}
                  </td>
                  <td className="state">{waitingOn(item)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : null}
        {listed.length > shown ? (
          <button type="button" className="btn more" onClick={() => setShown((count) => count + STEP)}>
            Show {Math.min(STEP, listed.length - shown)} more packets
          </button>
        ) : null}
      </section>
    </div>
  );
}
