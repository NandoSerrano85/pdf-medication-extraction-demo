import { useRef, useState } from "react";
import {
  actionWord,
  describeEvent,
  signatureMark,
  signatureSummary,
  signerLine,
  standingEntry,
  valueEntries,
} from "../lib/changelog";
import { formatWhen } from "../lib/format";
import type { AuditEvent, Medication, SignatureCounts } from "../types";

function Signature({ event }: { event: AuditEvent }) {
  const { mark, text } = signatureMark(event);
  return (
    <span className={`signature ${mark}`} title={event.signature || undefined}>
      {mark === "ok" ? "✓ " : mark === "bad" ? "! " : ""}
      {text}
    </span>
  );
}

// One signed entry: who, under which role, when, what, and the signature.
function Entry({ event, medications }: { event: AuditEvent; medications: Medication[] }) {
  return (
    <li className="log-entry">
      <div className="log-what">{describeEvent(event, medications)}</div>
      <div className="log-who">
        {signerLine(event)} · {formatWhen(event.ts)} · <Signature event={event} />
      </div>
    </li>
  );
}

export function ChangeLogList({
  audit,
  medications,
}: {
  audit: AuditEvent[];
  medications: Medication[];
}) {
  return (
    <ul className="log-list">
      {audit
        .slice()
        .reverse()
        .map((event) => (
          <Entry key={event.id} event={event} medications={medications} />
        ))}
    </ul>
  );
}

interface QuickProps {
  audit: AuditEvent[];
  signatures?: SignatureCounts;
  medications: Medication[];
}

// A button that opens the whole signed log over the screen, from anywhere.
export function ChangeLogButton({ audit, signatures, medications }: QuickProps) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [who, setWho] = useState("");
  const total = signatures?.entries ?? audit.length;
  const people = [...new Set(audit.map((event) => event.signer_name || event.reviewer))];
  const shown = who
    ? audit.filter((event) => (event.signer_name || event.reviewer) === who)
    : audit;
  const trouble = (signatures?.problems ?? 0) > 0;
  return (
    <>
      <button
        type="button"
        className={trouble ? "btn log-button bad" : "btn log-button"}
        onClick={() => dialog.current?.showModal()}
      >
        {trouble ? "! " : ""}Change log ({total})
      </button>
      <dialog ref={dialog} className="log-dialog" aria-label="Signed change log">
        <div className="med-head">
          <h3>Signed change log</h3>
          <button type="button" className="btn" onClick={() => dialog.current?.close()}>
            Close
          </button>
        </div>
        <p className={trouble ? "banner bad" : "findings-note"}>{signatureSummary(signatures)}</p>
        {people.length > 1 ? (
          <label className="log-filter">
            Show{" "}
            <select value={who} onChange={(event) => setWho(event.target.value)}>
              <option value="">everyone</option>
              {people.map((person) => (
                <option key={person} value={person}>
                  {person}
                </option>
              ))}
            </select>
          </label>
        ) : null}
        {audit.length === 0 ? (
          <p className="empty">
            Nobody has confirmed or changed anything on this packet. Each confirmation and change
            will be listed here, signed with the person's name, role and the time.
          </p>
        ) : (
          <ChangeLogList audit={shown} medications={medications} />
        )}
        {total > audit.length ? (
          <p className="findings-note">
            Showing the newest {audit.length} of {total}. The review record has them all.
          </p>
        ) : null}
      </dialog>
    </>
  );
}

// Under one value: who made the decision that stands, and the value's own log.
export function ValueSignature({
  audit,
  medication,
  field,
}: {
  audit: AuditEvent[];
  medication: Medication;
  field: string;
}) {
  const entries = valueEntries(audit, medication.id, field);
  if (entries.length === 0) return null;
  const standing = standingEntry(audit, medication.id, field);
  return (
    <details className="value-log">
      <summary>
        {standing ? (
          <>
            {actionWord(standing)} by {signerLine(standing)}, {formatWhen(standing.ts)} ·{" "}
            <Signature event={standing} />
          </>
        ) : (
          <>No decision stands on this value now. See its log ({entries.length})</>
        )}
      </summary>
      <ChangeLogList audit={entries} medications={[medication]} />
    </details>
  );
}
