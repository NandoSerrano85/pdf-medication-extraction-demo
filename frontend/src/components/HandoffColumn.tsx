import { useState } from "react";
import { handoffCsvUrl, logHandoffCopy } from "../api";
import { copyLogged, exportLine, handoffText, readyLine, valueText } from "../lib/handoff";
import type { CopyResult } from "../lib/handoff";
import { tallMan } from "../lib/tallMan";
import type { CaseDetail, FieldKey, HandoffPacket, Medication } from "../types";

interface Props {
  detail: CaseDetail;
  selectedId: string | null;
  // False for a role that may read but not change values.
  canReview: boolean;
  onFocus: (medication: Medication, field: FieldKey) => void;
  // Opens a held-back medication on the Clinical reviewer screen.
  onResolve: (medicationId: string) => void;
}

// One case, split by who receives it. Both lists show at once so the
// difference between them can be read without a click.
export function HandoffColumn({ detail, selectedId, canReview, onFocus, onResolve }: Props) {
  const handoff = detail.handoff;
  const byId = new Map(detail.extraction.medications.map((item) => [item.id, item]));
  const show = (id: string) => {
    const medication = byId.get(id);
    if (medication) onFocus(medication, "medication_name");
  };
  return (
    <aside className="review handoff">
      <p className="findings-note handoff-note">{handoff.note}</p>
      {handoff.recipients.map((packet) => (
        <Packet
          key={`${handoff.case_id}-${packet.id}`}
          packet={packet}
          caseId={handoff.case_id}
          title={detail.title}
          selectedId={selectedId}
          canReview={canReview}
          onShow={show}
          onResolve={onResolve}
        />
      ))}
    </aside>
  );
}

function Packet({
  packet,
  caseId,
  title,
  selectedId,
  canReview,
  onShow,
  onResolve,
}: {
  packet: HandoffPacket;
  caseId: string;
  title: string;
  selectedId: string | null;
  canReview: boolean;
  onShow: (medicationId: string) => void;
  onResolve: (medicationId: string) => void;
}) {
  // What was last taken off this screen, and when. It stays until the case
  // changes, so "did I already send this?" has an answer on the screen.
  const [taken, setTaken] = useState<string | null>(null);
  const [copyFailed, setCopyFailed] = useState<CopyResult | null>(null);
  const [copying, setCopying] = useState(false);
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
                <button type="button" className="btn" onClick={() => onResolve(item.medication_id)}>
                  {canReview ? "Check it now" : "See it on the Clinical reviewer screen"}
                  <span className="sr-only">: {tallMan(item.medication_name)}</span>
                </button>
              </li>
            ))}
          </ul>
          <p className="findings-note">
            {canReview
              ? "Each one joins the list below as soon as you settle it."
              : "A clinical reviewer settles these. Each one joins the list below as soon as it is settled."}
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
                <span>{tallMan(flag.message)}</span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {packet.removed.length ? (
        <p className="findings-note">
          Marked wrong by a reviewer and not sent: {tallMan(packet.removed.join(", "))}.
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
          <a
            className="btn primary"
            href={handoffCsvUrl(caseId, packet.id)}
            download
            onClick={() => setTaken(exportLine("Downloaded", packet, new Date()))}
          >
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
    </section>
  );
}
