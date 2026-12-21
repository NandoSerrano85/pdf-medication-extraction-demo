import { recordUrl } from "../api";
import type { AuditEvent } from "../types";

// "3 decisions by nurse" or "No decisions yet".
export function recordLine(audit: AuditEvent[]): string {
  if (audit.length === 0) return "No decisions yet. The record will show every value as the software read it.";
  const people = [...new Set(audit.map((event) => event.reviewer))];
  const count = audit.length === 1 ? "1 decision" : `${audit.length} decisions`;
  return `${count} so far, by ${people.join(" and ")}.`;
}

export function RecordLinks({ caseId, audit }: { caseId: string; audit: AuditEvent[] }) {
  return (
    <section className="findings record-links">
      <div className="med-head">
        <h3>Review record</h3>
      </div>
      <p className="findings-note">
        One document for the file: every value with its page, what the software first read, who
        confirmed or corrected it and when, and what was still open. {recordLine(audit)}
      </p>
      <div className="actions">
        <a className="btn primary" href={recordUrl(caseId, "pdf")} download>
          Download the record (PDF)
        </a>
        <a className="btn" href={recordUrl(caseId, "csv")} download>
          As a spreadsheet
        </a>
      </div>
    </section>
  );
}
