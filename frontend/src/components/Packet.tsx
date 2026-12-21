import type { Evidence, PacketCheck } from "../types";
import { CheckButton, countLine, type OnCheck } from "./CheckButton";
import { Fold } from "./Fold";

interface Props {
  packet: PacketCheck;
  onEvidence: (evidence: Evidence) => void;
  // Given to a role that may review. Without it the findings are read-only.
  onCheck?: OnCheck;
  // False folds the section to its heading until it is opened.
  startOpen?: boolean;
}

export function hasFindings(packet: PacketCheck): boolean {
  return (
    packet.copies.length > 0 ||
    packet.attention > 0 ||
    packet.near.length + packet.other_patient.length + packet.missing.length > 0
  );
}

// "Pages 3, 4 and 5 are copies of page 2."
export function copyLine(group: { page: number; copies: number[] }): string {
  const pages = group.copies.map(String);
  const listed =
    pages.length > 1 ? `${pages.slice(0, -1).join(", ")} and ${pages[pages.length - 1]}` : pages[0];
  return pages.length > 1
    ? `Pages ${listed} are copies of page ${group.page}.`
    : `Page ${listed} is a copy of page ${group.page}.`;
}

export function Packet({ packet, onEvidence, onCheck, startOpen }: Props) {
  if (!hasFindings(packet)) return null;

  function chip(page: number, label: string, text = "", quiet = false) {
    return (
      <button
        key={`${label}-${page}`}
        type="button"
        className={quiet ? "page-chip quiet" : "page-chip"}
        onClick={() =>
          onEvidence({ medication_id: null, medication_name: label, page, source_text: text })
        }
      >
        Page {page}
      </button>
    );
  }

  return (
    <Fold
      id="section-packet"
      className="packet-check"
      startOpen={startOpen}
      head={
        <>
          <h3>Packet check</h3>
          <span className={packet.attention ? "pill warn" : "pill ok"}>
            {countLine(packet.attention, packet.settled_checks ?? 0)}
          </span>
        </>
      }
    >
      <p className="findings-note">
        {packet.page_count} pages, {packet.unique_pages} of them different. {packet.note}
      </p>
      <ul>
        {packet.other_patient.map((item) => (
          <li key={`other-${item.page}`} className={item.check?.settled ? "finding met" : "finding"}>
            <div className="finding-head">
              <span className="pill bad">Another patient</span>
              <strong>{item.reason}</strong>
            </div>
            <p>Medications read from this page are flagged. Mark them wrong if they do not belong.</p>
            <div className="value-line">
              {chip(item.page, "Another patient")}
              <CheckButton check={item.check} onCheck={onCheck} />
            </div>
          </li>
        ))}
        {packet.missing.map((item, index) => (
          <li key={`missing-${index}`} className={item.check?.settled ? "finding met" : "finding"}>
            <div className="finding-head">
              <span className="pill warn">May be missing</span>
              <strong>{item.reason}</strong>
            </div>
            <div className="value-line">
              {chip(item.page, "May be missing", item.source_text)}
              <CheckButton check={item.check} onCheck={onCheck} />
            </div>
          </li>
        ))}
        {packet.near.map((item) => (
          <li key={`near-${item.page}`} className={item.check?.settled ? "finding met" : "finding"}>
            <div className="finding-head">
              <span className="pill warn">Almost the same</span>
              <strong>
                Page {item.page} is like page {item.like}, but not a copy. It was read in full.
              </strong>
            </div>
            <p>What is different on page {item.page}:</p>
            <div className="value-line">
              {item.differs.map((line) => (
                <button
                  key={line}
                  type="button"
                  className="page-chip"
                  onClick={() =>
                    onEvidence({
                      medication_id: null,
                      medication_name: "Different line",
                      page: item.page,
                      source_text: line,
                    })
                  }
                >
                  {line.length > 64 ? `${line.slice(0, 64)}…` : line}
                </button>
              ))}
              {chip(item.like, "Earlier page", "", true)}
              <CheckButton check={item.check} onCheck={onCheck} />
            </div>
          </li>
        ))}
        {packet.copy_groups.map((group) => (
          <li key={`copies-${group.page}`} className="finding met">
            <div className="finding-head">
              <span className="pill ok">Read once</span>
              <strong>{copyLine(group)}</strong>
            </div>
            <p>
              They differ only by fax headers, stamps or page numbers. You can still open each
              one.
            </p>
            <div className="value-line">
              {chip(group.page, "Original")}
              {group.copies.map((page) => chip(page, "Copy", "", true))}
            </div>
          </li>
        ))}
      </ul>
    </Fold>
  );
}
