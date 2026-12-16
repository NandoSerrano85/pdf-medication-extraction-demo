import { useState } from "react";
import { handoffCsvUrl } from "../api";
import { handoffText, readyLine, valueText } from "../lib/handoff";
import type { CaseDetail, FieldKey, HandoffPacket, Medication } from "../types";

interface Props {
  detail: CaseDetail;
  selectedId: string | null;
  onFocus: (medication: Medication, field: FieldKey) => void;
}

// One case, split by who receives it. Both lists show at once so the
// difference between them can be read without a click.
export function HandoffColumn({ detail, selectedId, onFocus }: Props) {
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
          key={packet.id}
          packet={packet}
          caseId={handoff.case_id}
          title={detail.title}
          selectedId={selectedId}
          onShow={show}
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
  onShow,
}: {
  packet: HandoffPacket;
  caseId: string;
  title: string;
  selectedId: string | null;
  onShow: (medicationId: string) => void;
}) {
  const [copied, setCopied] = useState<"yes" | "failed" | null>(null);
  const [name, ...rest] = packet.fields;
  const nothingReady = packet.ready.length === 0;

  async function copy() {
    try {
      await navigator.clipboard.writeText(handoffText(packet, title));
      setCopied("yes");
    } catch {
      setCopied("failed");
    }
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
                  {item.medication_name}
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
        <button type="button" className="btn" disabled={nothingReady} onClick={copy}>
          {copied === "yes" ? "Copied ✓" : "Copy as text"}
        </button>
      </div>
      {copied === "failed" ? (
        <div className="reasons">Your browser blocked copying. Use Download instead.</div>
      ) : null}
    </section>
  );
}
