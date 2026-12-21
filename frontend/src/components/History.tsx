import { useState } from "react";
import { formatDate, sentence } from "../lib/format";
import { CheckButton, settledLine, type OnClear } from "./CheckButton";

export { settledLine };
import type {
  DrugHistory,
  Evidence,
  HistoryCheck,
  HistoryEvent,
  MedicationHistory,
} from "../types";
import { Fold } from "./Fold";
import { tallMan } from "../lib/tallMan";

interface Props {
  history: MedicationHistory;
  onEvidence: (evidence: Evidence) => void;
  // Given to a role that may review. Without it the checks are read-only.
  onCheck?: (key: string, action: "confirm" | "reopen") => Promise<void>;
  // False folds the section to its heading until it is opened.
  startOpen?: boolean;
  // Given to a doctor only: clear a warning with a reason, or put it back.
  onClear?: OnClear;
}

const STATUS: Record<DrugHistory["status"], { label: string; pill: string }> = {
  active: { label: "Taking", pill: "pill ok" },
  on_hold: { label: "On hold", pill: "pill warn" },
  stopped: { label: "Stopped", pill: "pill" },
  mentioned: { label: "Mentioned only", pill: "pill" },
};

// The page's own word matters where two words mean different things: "held"
// is not "discontinued".
const SHOW_WORDING = new Set(["stopped", "held", "raised", "lowered", "changed"]);

export function regimen(dose: string | null, frequency: string | null): string {
  return [dose, frequency].filter(Boolean).join(" ");
}

// "Started 5 mg → Raised 10 mg → Lowered 5 mg": the whole line at a glance.
export function summaryLine(drug: DrugHistory): string {
  return drug.events
    .map((event) => (event.dose ? `${event.label} ${event.dose}` : event.label))
    .join(" → ");
}

// A drug with a change or something to check opens by itself. A drug that
// was started once and never touched stays on one line.
export function opensByDefault(drug: DrugHistory): boolean {
  return drug.needs_check || drug.changes > 0;
}

// The check behind a line of wording on a drug, or on one page of it.
export function findCheck(
  drug: DrugHistory,
  text: string,
  page: number | null,
): HistoryCheck | undefined {
  return drug.checks.find((check) => check.text === text && check.page === page);
}

// The header count: what is still open, then what people have settled.
export function checkSummary(history: MedicationHistory): string {
  if (history.open_checks > 0) {
    const settled = history.settled_checks ? `, ${history.settled_checks} checked` : "";
    return `${history.open_checks} to check${settled}`;
  }
  return history.settled_checks ? `All ${history.settled_checks} checked` : "Nothing to check";
}

function CheckLine({
  text,
  check,
  onCheck,
  onClear,
}: {
  text: string;
  check: HistoryCheck | undefined;
  onCheck?: Props["onCheck"];
  onClear?: OnClear;
}) {
  return (
    <div className={check?.settled ? "history-check settled" : "history-check"}>
      <span className={check?.settled ? "event-meta" : "reasons"}>{text}</span>
      <CheckButton check={check} onCheck={onCheck}
 onClear={onClear} />
    </div>
  );
}

export function eventDate(event: HistoryEvent): string {
  if (!event.date) return "No date";
  return formatDate(event.date);
}

export function History({ history, onEvidence, onCheck, onClear, startOpen }: Props) {
  const [toggled, setToggled] = useState<Set<string>>(new Set());
  if (history.drugs.length === 0) return null;

  function flip(name: string) {
    setToggled((current) => {
      const next = new Set(current);
      if (next.has(name)) next.delete(name);
      else next.add(name);
      return next;
    });
  }

  return (
    <Fold
      id="section-history"
      className="history"
      startOpen={startOpen}
      head={
        <>
          <h3>Medication history</h3>
          <span className={history.open_checks ? "pill warn" : "pill ok"}>
            {checkSummary(history)}
          </span>
        </>
      }
    >
      <p className="findings-note">
        One line per drug across the whole packet, oldest first. {history.note}
      </p>
      <ul>
        {history.drugs.map((drug) => {
          const open = opensByDefault(drug) !== toggled.has(drug.name);
          const status = STATUS[drug.status];
          return (
            <li key={drug.name} className={drug.needs_check ? "drug check" : "drug"}>
              <button
                type="button"
                className="drug-head"
                aria-expanded={open}
                onClick={() => flip(drug.name)}
              >
                <strong>{tallMan(drug.name)}</strong>
                <span className={status.pill}>{status.label}</span>
                {drug.needs_check ? <span className="pill warn">Check</span> : null}
                <span className="drug-line">
                  {open
                    ? drug.current
                      ? `Now ${regimen(drug.current.dose, drug.current.frequency)}`
                      : ""
                    : summaryLine(drug)}
                </span>
              </button>
              {open ? (
                <>
                  {drug.conflicts.map((conflict) => (
                    <CheckLine
                      key={conflict}
                      text={conflict}
                      check={findCheck(drug, conflict, null)}
                      onCheck={onCheck}
 onClear={onClear}
                    />
                  ))}
                  <ol className="timeline">
                    {drug.events.map((event, index) => (
                      <li key={`${event.kind}-${event.page}-${index}`} className={event.kind}>
                        <span className="when">{eventDate(event)}</span>
                        <div>
                          <div className="value-line">
                            <strong>{event.label}</strong>
                            <span>
                              {regimen(event.dose, event.frequency)}
                              {event.earlier_dose && event.kind !== "stopped"
                                ? ` (was ${regimen(event.earlier_dose, event.earlier_frequency)})`
                                : ""}
                            </span>
                            <button
                              type="button"
                              className="page-chip"
                              onClick={() =>
                                onEvidence({
                                  medication_id: drug.medication_ids[0] || null,
                                  medication_name: drug.name,
                                  page: event.page,
                                  source_text: event.source_text,
                                })
                              }
                            >
                              Page {event.page}
                            </button>
                            {event.also.map((other, at) => (
                              <button
                                key={`${other.page}-${at}`}
                                type="button"
                                className="page-chip quiet"
                                title="This page says the same thing"
                                onClick={() =>
                                  onEvidence({
                                    medication_id: drug.medication_ids[0] || null,
                                    medication_name: drug.name,
                                    page: other.page,
                                    source_text: other.source_text,
                                  })
                                }
                              >
                                Also page {other.page}
                              </button>
                            ))}
                          </div>
                          <div className="event-meta">
                            {[
                              event.prescriber,
                              event.wording && SHOW_WORDING.has(event.kind)
                                ? `The page says "${event.wording}"`
                                : null,
                              event.basis === "worked_out"
                                ? "Worked out, not written on the page"
                                : null,
                              event.date_basis === "page" ? "Dated by the page it is on" : null,
                            ]
                              .filter(Boolean)
                              .join(" · ")}
                          </div>
                          {event.note ? <div className="event-meta">{event.note}</div> : null}
                          {event.check.map((reason) => (
                            <CheckLine
                              key={reason}
                              text={sentence(reason)}
                              check={findCheck(drug, reason, event.page)}
                              onCheck={onCheck}
 onClear={onClear}
                            />
                          ))}
                        </div>
                      </li>
                    ))}
                  </ol>
                </>
              ) : null}
            </li>
          );
        })}
      </ul>
    </Fold>
  );
}
