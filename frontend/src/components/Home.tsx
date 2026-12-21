import { useEffect, useMemo, useState } from "react";
import {
  byDoctor,
  byInsurer,
  byPatient,
  firstTile,
  homeKind,
  homeTiles,
  patientLabel,
  plainWritten,
  sendLine,
  waitingOn,
  workBars,
} from "../lib/people";
import type { CaseSummary, MyPrescription, User } from "../types";
import { MyPrescriptions, useMyPrescriptions } from "./MyPrescriptions";
import type { OnPrescription } from "./PrescriberAnswer";
import { WorkChart } from "./WorkChart";

type Grouping = "patients" | "doctors" | "insurance";

// "Noor" for Noor Nurse, "Dr. Ortega" for Dr. Luis Ortega: a title alone is
// not a name.
export function greetingName(name: string): string {
  const words = name.trim().split(/\s+/);
  if (words.length > 1 && words[0].endsWith(".")) return `${words[0]} ${words[words.length - 1]}`;
  return words[0] || "";
}

// The tile for a doctor's own orders. It lists orders, not packets.
const ORDERS = "orders";
// Table rows and group cards drawn at once.
const STEP = 50;
const GROUP_STEP = 24;
// Packets listed in one group card before "Show all".
const LINKS = 6;

// The first screen after sign-in. The top half is this person's own work.
// The bottom half is every packet, grouped by who it connects.
export function Home({
  user,
  cases,
  loading,
  failed,
  onOpen,
  ordersKey,
  onOpenOrder,
  onAnswerOrder,
}: {
  user: User;
  cases: CaseSummary[];
  loading: boolean;
  // The list could not be loaded. A count is then unknown, not zero.
  failed?: boolean;
  onOpen: (caseId: string) => void;
  // For a doctor: their own orders across every packet, answered here.
  ordersKey?: string;
  onOpenOrder?: (row: MyPrescription) => void;
  onAnswerOrder?: (caseId: string, ...rest: Parameters<OnPrescription>) => Promise<void>;
}) {
  const hasOrders = user.permissions.includes("own_prescriptions") && Boolean(onOpenOrder && onAnswerOrder);
  const orders = useMyPrescriptions(ordersKey || user.username, hasOrders);
  const kind = homeKind(user);
  const tiles = useMemo(() => homeTiles(kind, cases), [kind, cases]);
  const [tileId, setTileId] = useState<string | null>(null);
  const [grouping, setGrouping] = useState<Grouping>(
    kind === "adjuster" ? "insurance" : "patients",
  );
  // A doctor's own orders open first, from the first moment: nobody else can
  // answer them. The choice is made once. It never changes under the person
  // when the orders arrive after the packets.
  const showOrders = hasOrders && (tileId === ORDERS || tileId === null);
  const tile = tiles.find((item) => item.id === tileId) || firstTile(tiles);
  const bars = useMemo(() => workBars(kind, tile.cases), [kind, tile]);
  // Long lists are drawn a step at a time, so Home opens at once with
  // thousands of packets.
  const [rows, setRows] = useState(STEP);
  const [groups, setGroups] = useState(GROUP_STEP);
  useEffect(() => setRows(STEP), [tile.id]);
  useEffect(() => setGroups(GROUP_STEP), [grouping]);
  const total = cases.length;
  const patients = useMemo(() => byPatient(cases), [cases]);
  const doctors = useMemo(() => byDoctor(cases), [cases]);
  const insurers = useMemo(() => byInsurer(cases), [cases]);

  const groupCount =
    grouping === "patients" ? patients.length : grouping === "doctors" ? doctors.length : insurers.length;

  return (
    <div className="home">
      <header className="home-head">
        <p className="kicker">Practice records, not real patients</p>
        <h2>Your work, {greetingName(user.name)}</h2>
      </header>

      <div className={hasOrders ? "home-tiles five" : "home-tiles"} role="tablist" aria-label="Your work">
        {hasOrders ? (
          <button
            type="button"
            role="tab"
            aria-selected={showOrders}
            className={showOrders ? "active" : ""}
            title="Orders that name you, waiting for your answer"
            onClick={() => setTileId(ORDERS)}
          >
            <strong aria-label={orders.listed ? undefined : "not loaded"}>
              {orders.listed ? orders.listed.open : "–"}
            </strong>
            <span>Your orders</span>
          </button>
        ) : null}
        {tiles.map((item) => (
          <button
            key={item.id}
            type="button"
            role="tab"
            aria-selected={!showOrders && item.id === tile.id}
            className={[
              !showOrders && item.id === tile.id ? "active" : "",
              item.warn && item.cases.length ? "warn" : "",
            ].join(" ")}
            title={item.hint}
            onClick={() => setTileId(item.id)}
          >
            <strong aria-label={loading || failed ? "not loaded" : undefined}>
              {loading || failed ? "–" : item.cases.length}
            </strong>
            <span>{item.label}</span>
            {loading || failed || !total ? null : (
              <span className="share">
                <i style={{ width: `${Math.round((item.cases.length / total) * 100)}%` }} />
                <em>of {total}</em>
              </span>
            )}
          </button>
        ))}
      </div>

      {showOrders && onOpenOrder && onAnswerOrder ? (
        <>
          <MyPrescriptions
            listed={orders.listed}
            failure={orders.failure}
            cases={cases}
            onOpen={onOpenOrder}
            onAnswer={onAnswerOrder}
          />
          {/* The chart every other role sees stays on a doctor's Home too. */}
          {tile.cases.length ? (
            <section className="home-card">
              <div className="med-head">
                <h3>{tile.label}</h3>
                <span className="pill">
                  {tile.cases.length.toLocaleString("en-US")} {tile.cases.length === 1 ? "packet" : "packets"}
                </span>
              </div>
              <WorkChart
                bars={bars}
                flaggedUnit={["flagged value", "flagged values"]}
                onOpen={onOpen}
              />
            </section>
          ) : null}
        </>
      ) : (
      <section className="home-card">
        <div className="med-head">
          <h3>{tile.label}</h3>
          <span className="pill">
            {tile.cases.length} {tile.cases.length === 1 ? "packet" : "packets"}
          </span>
        </div>
        {loading ? <p>Loading packets…</p> : null}
        {failed && !loading ? <p className="home-empty">The packets could not be loaded.</p> : null}
        {!loading && !failed && tile.cases.length === 0 ? (
          <p className="home-empty">
            {user.sees_all === false && cases.length === 0
              ? "No patients are assigned to you yet. An admin chooses which patients you see."
              : "Nothing here right now."}
          </p>
        ) : null}
        {tile.cases.length ? (
          <div className="home-split">
            <WorkChart
              bars={bars}
              flaggedUnit={kind === "adjuster" ? ["rule flag", "rule flags"] : ["flagged value", "flagged values"]}
              onOpen={onOpen}
            />
            <table className="work-table">
              <thead>
                <tr>
                  <th scope="col">Patient</th>
                  <th scope="col">Doctor, insurer</th>
                  <th scope="col">Waiting on</th>
                </tr>
              </thead>
              <tbody>
                {tile.cases.slice(0, rows).map((item) => (
                  <tr key={item.case_id}>
                    <th scope="row">
                      <button type="button" onClick={() => onOpen(item.case_id)}>
                        <strong>{patientLabel(item)}</strong>
                        <em>{item.title}</em>
                      </button>
                    </th>
                    <td className="links">
                      <span>{item.doctors.map((doctor) => doctor.name).join(", ") || "No doctor read"}</span>
                      {/* Shown only when written, so the packets that name an
                          insurer stand out. The packet says when none was. */}
                      {item.insurance.insurer ? <span>{plainWritten(item.insurance.insurer)}</span> : null}
                    </td>
                    <td className="state">{waitingOn(item)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null}
        {tile.cases.length > rows ? (
          <button type="button" className="btn more" onClick={() => setRows((count) => count + STEP)}>
            Show {Math.min(STEP, tile.cases.length - rows)} more packets
          </button>
        ) : null}
      </section>
      )}

      <section className="home-card">
        <div className="med-head">
          <h3>Everything, by who it connects</h3>
          <div className="screens" role="tablist" aria-label="Group by">
            {(
              [
                ["patients", `Patients (${patients.length})`],
                ["doctors", `Doctors (${doctors.length})`],
                ["insurance", `Insurance (${insurers.length})`],
              ] as [Grouping, string][]
            ).map(([id, label]) => (
              <button
                key={id}
                type="button"
                role="tab"
                aria-selected={grouping === id}
                className={grouping === id ? "active" : ""}
                onClick={() => setGrouping(id)}
              >
                {label}
              </button>
            ))}
          </div>
        </div>

        {grouping === "patients" ? (
          <div className="group-grid">
            {patients.slice(0, groups).map((group) => (
              <article key={group.key} className="group">
                <h4>{group.name || "Patient not named on the packet"}</h4>
                {group.names_to_check > 0 ? (
                  <p className="name-to-check">
                    Name to check on {group.names_to_check}{" "}
                    {group.names_to_check === 1 ? "packet" : "packets"}
                  </p>
                ) : null}
                <p className="ids">
                  {[
                    group.date_of_birth ? `Born ${plainWritten(group.date_of_birth)}` : null,
                    group.record_numbers.length ? `Record ${group.record_numbers.join(", ")}` : null,
                  ]
                    .filter(Boolean)
                    .join(" · ") || "No date of birth or record number written"}
                </p>
                <dl>
                  <div>
                    <dt>Doctors</dt>
                    <dd>{group.doctors.map((doctor) => doctor.name).join(", ") || "None read"}</dd>
                  </div>
                  <div>
                    <dt>Insurance</dt>
                    <dd>{group.insurers.map(plainWritten).join(", ") || "Not written on the packet"}</dd>
                  </div>
                </dl>
                <PacketLinks cases={group.cases} onOpen={onOpen} />
              </article>
            ))}
          </div>
        ) : null}

        {grouping === "doctors" ? (
          <div className="group-grid">
            {doctors.length === 0 ? <p className="home-empty">No doctor has been read yet.</p> : null}
            {doctors.slice(0, groups).map((group) => (
              <article key={group.key} className="group">
                <h4>{group.name}</h4>
                <p className="ids">
                  {group.medication_count} {group.medication_count === 1 ? "order" : "orders"}
                  {group.needs_review
                    ? ` · ${group.needs_review} ${group.needs_review === 1 ? "needs" : "need"} attention`
                    : ""}
                </p>
                <dl>
                  <div>
                    <dt>Patients</dt>
                    <dd>{group.patients.join(", ") || "Not named on the packet"}</dd>
                  </div>
                </dl>
                <PacketLinks cases={group.cases} onOpen={onOpen} withPatient />
              </article>
            ))}
          </div>
        ) : null}

        {grouping === "insurance" ? (
          <div className="group-grid">
            {insurers.slice(0, groups).map((group) => (
              <article key={group.key || "none"} className="group">
                <h4>{group.name ? plainWritten(group.name) : "Insurer not written on the packet"}</h4>
                <p className="ids">
                  {sendLine({ ready: group.ready, held: group.held, complete: group.held === 0 && group.ready > 0 })}
                  {group.claim_numbers.length ? ` · Claim ${group.claim_numbers.join(", ")}` : ""}
                </p>
                <dl>
                  <div>
                    <dt>Patients</dt>
                    <dd>{group.patients.join(", ") || "Not named on the packet"}</dd>
                  </div>
                </dl>
                <PacketLinks cases={group.cases} onOpen={onOpen} withPatient send />
              </article>
            ))}
          </div>
        ) : null}
        {groupCount > groups ? (
          <button type="button" className="btn more" onClick={() => setGroups((count) => count + GROUP_STEP)}>
            Show {Math.min(GROUP_STEP, groupCount - groups)} more
          </button>
        ) : null}
      </section>
    </div>
  );
}

function PacketLinks({
  cases,
  onOpen,
  withPatient = false,
  send = false,
}: {
  cases: CaseSummary[];
  onOpen: (caseId: string) => void;
  withPatient?: boolean;
  send?: boolean;
}) {
  // A doctor or an insurer can have hundreds of packets.
  const [all, setAll] = useState(false);
  const shown = all ? cases : cases.slice(0, LINKS);
  return (
    <ul className="packet-links">
      {shown.map((item) => (
        <li key={item.case_id}>
          <button type="button" onClick={() => onOpen(item.case_id)}>
            <strong>{withPatient ? `${patientLabel(item)}: ${item.title}` : item.title}</strong>
            <span>{send && item.extracted ? sendLine(item.insurance) : waitingOn(item)}</span>
          </button>
        </li>
      ))}
      {cases.length > LINKS && !all ? (
        <li>
          <button type="button" className="more" onClick={() => setAll(true)}>
            <strong>Show all {cases.length.toLocaleString("en-US")} packets</strong>
          </button>
        </li>
      ) : null}
    </ul>
  );
}
