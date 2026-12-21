import { useState, type ReactNode } from "react";
import { handoffCsvUrl, logHandoffCopy, priorAuthPdfUrl } from "../api";
import { priorAuthLine } from "./PriorAuth";
import { copyLogged, exportLine, handoffText, readyLine, valueText } from "../lib/handoff";
import { outboundNote, sendLine } from "../lib/outbound";
import type {
  CaseDetail,
  FieldKey,
  HandoffPacket,
  Medication,
  OutboundDestination,
  PriorAuthView,
} from "../types";
import { SendOut } from "./SendOut";
import { tallMan } from "../lib/tallMan";

interface Props {
  detail: CaseDetail;
  selectedId: string | null;
  onFocus: (medication: Medication, field: FieldKey) => void;
  // The buttons that switch this column between screens.
  tabs?: ReactNode;
  // Sends a recipient's list outward, or tries a failed message again.
  onSend: (destination: OutboundDestination) => Promise<void>;
}

// One case, split by who receives it. Both lists show at once so the
// difference between them can be read without a click.
export function HandoffColumn({ detail, selectedId, onFocus, tabs, onSend }: Props) {
  const handoff = detail.handoff;
  const outbound = detail.outbound;
  const patient = detail.people.patient.name?.value ?? null;
  const to = new Map((outbound?.destinations ?? []).map((item) => [item.id, item]));
  const records = to.get("records");
  const byId = new Map(detail.extraction.medications.map((item) => [item.id, item]));
  const show = (id: string) => {
    const medication = byId.get(id);
    if (medication) onFocus(medication, "medication_name");
  };
  return (
    <aside className="review handoff">
      {tabs}
      <p className="findings-note handoff-note">{outboundNote(outbound, handoff.note)}</p>
      {handoff.recipients.map((packet) => (
        <Packet
          key={packet.id}
          packet={packet}
          caseId={handoff.case_id}
          title={detail.title}
          selectedId={selectedId}
          onShow={show}
          sending={
            to.get(packet.id) ? (
              <SendOut destination={to.get(packet.id)!} patient={patient} onSend={onSend} />
            ) : null
          }
          priorAuth={packet.id === "insurance" ? detail.prior_auth : undefined}
          sendingOn={Boolean(to.get(packet.id)?.on)}
        />
      ))}
      {records ? (
        <section className="findings packet records">
          <div className="med-head">
            <h3>For the records system</h3>
            <span className={records.ready && !records.held ? "pill ok" : "pill warn"}>
              {recordsLine(records)}
            </span>
          </div>
          <p className="findings-note">
            For the patient's chart: every medication settled here, with its start date and the
            page it was read from.
          </p>
          <SendOut destination={records} patient={patient} onSend={onSend} />
        </section>
      ) : null}
      {outbound?.sends.length ? (
        <section className="findings send-log">
          <h3>Send log</h3>
          <ul>
            {outbound.sends.map((row) => (
              <li key={row.id}>{sendLine(row)}</li>
            ))}
          </ul>
          <p className="findings-note">
            Each line is signed in the change log with the person who sent it.
          </p>
        </section>
      ) : null}
    </aside>
  );
}

// "3 of 4 ready" for the records system, in the words the other lists use.
function recordsLine(destination: OutboundDestination): string {
  const total = destination.ready + destination.held;
  if (total === 0) return "Nothing to send";
  if (destination.held === 0) return total === 1 ? "1 ready" : `All ${total} ready`;
  return `${destination.ready} of ${total} ready`;
}

function Packet({
  packet,
  caseId,
  title,
  selectedId,
  onShow,
  sending,
  sendingOn,
  priorAuth,
}: {
  // The send status and button for this recipient.
  sending: ReactNode;
  // The owner has set up sending to this recipient.
  sendingOn: boolean;
  // Prior authorization requests, listed with the insurance only.
  priorAuth?: PriorAuthView;
  packet: HandoffPacket;
  caseId: string;
  title: string;
  selectedId: string | null;
  onShow: (medicationId: string) => void;
}) {
  const [copying, setCopying] = useState(false);
  const [copyFailed, setCopyFailed] = useState<"not_logged" | "blocked" | null>(null);
  const [taken, setTaken] = useState<string | null>(null);
  const [name, ...rest] = packet.fields;
  const nothingReady = packet.ready.length === 0;

  // The access log entry is saved first. Without it nothing is copied.
  async function copy() {
    setCopying(true);
    const result = await copyLogged(
      handoffText(packet, title),
      () => logHandoffCopy(caseId, packet.id),
      navigator.clipboard,
    );
    setCopying(false);
    setCopyFailed(result === "copied" ? null : result);
    if (result === "copied") setTaken(exportLine("Copied", packet, new Date()));
  }

  return (
    <section className={`findings packet ${packet.id}`}>
      <div className="med-head">
        <h3>For the {packet.label.toLowerCase()}</h3>
        <span className={packet.complete ? "pill ok" : "pill warn"}>{readyLine(packet)}</span>
      </div>
      <p className="findings-note">{packet.purpose}</p>

      {packet.facts.length ? (
        <dl className="facts">
          {packet.facts.map((fact) => (
            <div key={fact.label}>
              <dt>{fact.label}</dt>
              <dd>{fact.value}</dd>
            </div>
          ))}
        </dl>
      ) : null}
      {packet.missing_facts.length ? (
        <p className="findings-note">
          Not written in this packet: {packet.missing_facts.join(", ").toLowerCase()}.
        </p>
      ) : null}

      {packet.held.length ? (
        <div className="held">
          <h4>Held back until checked</h4>
          <ul>
            {packet.held.map((item) => (
              <li key={item.medication_id}>
                <button type="button" className="page-chip" onClick={() => onShow(item.medication_id)}>
                  {tallMan(item.medication_name)}
                  {item.page ? ` · Page ${item.page}` : ""}
                </button>
                <div className="reasons">{item.reasons.join(". ")}.</div>
              </li>
            ))}
          </ul>
          <p className="findings-note">
            A clinical reviewer settles these on the Clinical reviewer screen. They join this list
            as soon as they are settled.
          </p>
        </div>
      ) : null}

      <h4>{nothingReady ? "Nothing is ready to send yet" : "Ready to send"}</h4>
      <ul className="send-list">
        {packet.ready.map((item) => (
          <li key={item.medication_id} className={item.medication_id === selectedId ? "selected" : ""}>
            <div className="send-head">
              <strong>{valueText(name.key, item.values[name.key])}</strong>
              {packet.cites_page && item.page ? (
                <button type="button" className="page-chip" onClick={() => onShow(item.medication_id)}>
                  Page {item.page}
                </button>
              ) : null}
            </div>
            <dl>
              {rest.map((field) => (
                <div key={field.key}>
                  <dt>{field.label}</dt>
                  <dd>{valueText(field.key, item.values[field.key])}</dd>
                </div>
              ))}
            </dl>
          </li>
        ))}
      </ul>

      {packet.flags.length ? (
        <div className="held">
          <h4>
            {packet.flags.length === 1 ? "1 rule flag" : `${packet.flags.length} rule flags`} to
            mention
          </h4>
          <ul>
            {packet.flags.map((flag) => (
              <li key={flag.id}>
                <strong>{flag.rule_title}</strong>
                <span>{flag.message}</span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {priorAuth ? (
        <PriorAuthList view={priorAuth} caseId={caseId} onShow={onShow} sending={sendingOn} />
      ) : null}

      {packet.removed.length ? (
        <p className="findings-note">
          Marked wrong by a reviewer and not sent: {packet.removed.join(", ")}.
        </p>
      ) : null}
      {packet.left_out.length ? (
        <p className="findings-note">
          Left out for the {packet.label.toLowerCase()}: {packet.left_out.join(", ").toLowerCase()}.
        </p>
      ) : null}

      <div className="actions">
        {nothingReady ? (
          <button type="button" className="btn primary" disabled>
            Download for the {packet.label.toLowerCase()}
          </button>
        ) : (
          <a className="btn primary" href={handoffCsvUrl(caseId, packet.id)} download>
            Download for the {packet.label.toLowerCase()}
          </a>
        )}
        <button type="button" className="btn" disabled={nothingReady || copying} onClick={copy}>
          Copy as text
        </button>
      </div>
      <div role="status">
        {copyFailed === "not_logged" ? (
          <div className="reasons">
            Nothing was copied, because the copy could not be written to the access log. Try again.
          </div>
        ) : copyFailed === "blocked" ? (
          <div className="reasons">Your browser blocked copying. Use Download instead.</div>
        ) : taken ? (
          <p className="taken">✓ {taken}</p>
        ) : null}
      </div>
      {sending}
    </section>
  );
}

// The prior authorization requests prepared on this packet, each with its
// download. They are prepared from a medication on the Clinical reviewer screen.
function PriorAuthList({
  view,
  caseId,
  onShow,
  sending,
}: {
  sending: boolean;
  view: PriorAuthView;
  caseId: string;
  onShow: (medicationId: string) => void;
}) {
  const made = view.items.filter((item) => item.request);
  return (
    <div className="held prior-auth-list">
      <h4>Prior authorization requests</h4>
      {made.length === 0 ? (
        <p className="findings-note">
          None prepared. A nurse or doctor prepares one from a medication on the Clinical reviewer
          screen.
        </p>
      ) : (
        <ul>
          {made.map((item) => (
            <li key={item.medication_id}>
              <button type="button" className="page-chip" onClick={() => onShow(item.medication_id)}>
                {tallMan(item.medication_name)}
              </button>
              <span>{priorAuthLine(item, sending)}</span>
              {item.document ? (
                <a className="btn" href={priorAuthPdfUrl(caseId, item.medication_id)} download>
                  Download request
                </a>
              ) : null}
            </li>
          ))}
        </ul>
      )}
      <p className="findings-note">{view.note}</p>
    </div>
  );
}
