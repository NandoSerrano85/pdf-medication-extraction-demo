import { formatDate, sentence } from "../lib/format";
import { drugCheck, warningCount, type MedWarnings, type SharedWarnings } from "../lib/warnings";
import type { DrugHistory, Evidence, Finding, HistoryEvent, OpioidCheck, OpioidView } from "../types";
import { CheckButton, type OnCheck, type OnClear } from "./CheckButton";
import { showSection } from "./Fold";
import { tallMan } from "../lib/tallMan";

interface Actions {
  onEvidence: (evidence: Evidence) => void;
  // Given to a role that may review. Without it the checks are read-only.
  onCheck?: OnCheck;
  // Given to a doctor only.
  onClear?: OnClear;
}

// What an opioid check says, in a sentence a reviewer can act on.
export function opioidCheckText(check: OpioidCheck, view: OpioidView): string {
  if (check.part === "duration" && view.duration) {
    const { days, first_date, last_date, threshold } = view.duration;
    return `Opioid use runs ${days} days, from ${formatDate(first_date)} to ${formatDate(last_date)}. The mark is ${threshold} days.`;
  }
  if (check.part === "sedative") {
    return `${sentence(check.text)} Taken together they add to drowsiness and slowed breathing.`;
  }
  if (check.part === "uncounted") {
    return `${sentence(check.text)} The opioid total leaves this order out, so the true total may be higher.`;
  }
  return sentence(check.text);
}

// "Jun 9: Raised 600 mg three times daily", one step of a drug's history.
export function stepLine(event: HistoryEvent): string {
  const what = [event.label, event.dose, event.frequency].filter(Boolean).join(" ");
  return event.date ? `${formatDate(event.date)}: ${what}` : what;
}

function RuleFlag({ finding, onEvidence }: { finding: Finding; onEvidence: Actions["onEvidence"] }) {
  return (
    <li className="warning">
      <span className="reasons">
        {finding.rule_title}. {finding.message}
      </span>
      {finding.evidence.map((item, index) =>
        item.page ? (
          <button
            key={`${item.medication_name}-${index}`}
            type="button"
            className="page-chip"
            onClick={() => onEvidence(item)}
          >
            {tallMan(item.medication_name)} · Page {item.page}
          </button>
        ) : null,
      )}
      <span className="event-meta">A written rule flagged this. It is evidence to read, not a decision.</span>
    </li>
  );
}

function OpioidLine({ check, view, onEvidence, onCheck, onClear }: { check: OpioidCheck; view: OpioidView } & Actions) {
  return (
    <li className={check.settled ? "warning settled" : "warning"}>
      <span className={check.settled ? "event-meta" : "reasons"}>{opioidCheckText(check, view)}</span>
      {check.page ? (
        <button
          type="button"
          className="page-chip"
          onClick={() =>
            onEvidence({
              medication_id: check.medication_id,
              medication_name: "",
              page: check.page,
              source_text: "",
            })
          }
        >
          Page {check.page}
        </button>
      ) : null}
      {check.part !== "uncounted" ? (
        <button type="button" className="btn quiet" onClick={() => showSection("section-opioids")}>
          See the arithmetic
        </button>
      ) : null}
      <CheckButton check={check} onCheck={onCheck} onClear={onClear} />
    </li>
  );
}

// Warnings that are about two or more medications, or about the packet as a
// whole. Shown once, above the medications they are about.
export function SharedWarningsCard({
  shared,
  opioids,
  onEvidence,
  onCheck,
  onClear,
}: { shared: SharedWarnings; opioids: OpioidView } & Actions) {
  if (shared.checks.length === 0 && shared.flags.length === 0) return null;
  const count = warningCount(shared.open, shared.settled);
  return (
    <section className={shared.open > 0 ? "shared-warnings open" : "shared-warnings"} aria-label="Warnings about more than one medication">
      <div className="med-head">
        <h4>About more than one medication</h4>
        {count ? <span className="count">{count}</span> : null}
      </div>
      <ul className="warnings">
        {[...shared.checks].sort((a, b) => Number(a.settled) - Number(b.settled)).map((check) => (
          <OpioidLine
            key={check.key}
            check={check}
            view={opioids}
            onEvidence={onEvidence}
            onCheck={onCheck}
            onClear={onClear}
          />
        ))}
        {shared.flags.map((finding) => (
          <RuleFlag key={finding.id} finding={finding} onEvidence={onEvidence} />
        ))}
      </ul>
    </section>
  );
}

function DrugSteps({ drug, onEvidence, onCheck, onClear }: { drug: DrugHistory } & Actions) {
  const show = (event: HistoryEvent) =>
    onEvidence({
      medication_id: drug.medication_ids[0] || null,
      medication_name: drug.name,
      page: event.page,
      source_text: event.source_text,
    });
  return (
    <>
      {drug.conflicts.map((conflict) => {
        const check = drugCheck(drug, conflict, null);
        return (
          <li key={conflict} className={check?.settled ? "warning settled" : "warning"}>
            <span className={check?.settled ? "event-meta" : "reasons"}>{conflict}</span>
            <CheckButton check={check} onCheck={onCheck} onClear={onClear} />
          </li>
        );
      })}
      <li className="steps">
        <ol>
          {drug.events.map((event, index) => (
            <li key={`${event.kind}-${event.page}-${index}`} className={event.check.length ? "check" : ""}>
              <button type="button" title="Show on the page" onClick={() => show(event)}>
                {stepLine(event)}
              </button>
              <span className="event-meta">
                {[event.prescriber, `page ${event.page}`, event.basis === "worked_out" ? "worked out, not written" : null]
                  .filter(Boolean)
                  .join(" · ")}
              </span>
              {event.check.map((reason) => {
                const check = drugCheck(drug, reason, event.page);
                return (
                  <span key={reason} className={check?.settled ? "warning settled" : "warning"}>
                    <span className={check?.settled ? "event-meta" : "reasons"}>{sentence(reason)}</span>
                    <CheckButton check={check} onCheck={onCheck} onClear={onClear} />
                  </span>
                );
              })}
            </li>
          ))}
        </ol>
      </li>
    </>
  );
}

// What to know about one medication beyond its five values: rule flags that
// name it, an order the opioid total left out, and how the drug changed
// across the packet. It sits on the medication's own card.
export function MedicationWarnings({
  warnings,
  opioids,
  onEvidence,
  onCheck,
  onClear,
}: { warnings: MedWarnings | undefined; opioids: OpioidView } & Actions) {
  if (!warnings) return null;
  const { flags, checks, drug, historyOn } = warnings;
  if (flags.length === 0 && checks.length === 0 && !drug && !historyOn) return null;
  return (
    <ul className="warnings on-card">
      {checks.map((check) => (
        <OpioidLine
          key={check.key}
          check={check}
          view={opioids}
          onEvidence={onEvidence}
          onCheck={onCheck}
          onClear={onClear}
        />
      ))}
      {flags.map((finding) => (
        <RuleFlag key={finding.id} finding={finding} onEvidence={onEvidence} />
      ))}
      {drug ? <DrugSteps drug={drug} onEvidence={onEvidence} onCheck={onCheck} onClear={onClear} /> : null}
      {historyOn ? (
        <li className="event-meta">
          Another order for {historyOn} is on this packet. Its history and what to check are on the
          first {historyOn} card.
        </li>
      ) : null}
    </ul>
  );
}
