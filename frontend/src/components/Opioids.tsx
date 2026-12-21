import type { Evidence, OpioidCheck, OpioidView } from "../types";
import { formatDate as eventDate } from "../lib/format";
import { CheckButton, countLine, type OnCheck, type OnClear } from "./CheckButton";
import { Fold } from "./Fold";
import { tallMan } from "../lib/tallMan";

interface Props {
  view: OpioidView;
  onEvidence: (evidence: Evidence) => void;
  // Given to a role that may review. Without it the findings are read-only.
  onCheck?: OnCheck;
  // False folds the section to its heading until it is opened.
  startOpen?: boolean;
  // Given to a doctor only.
  onClear?: OnClear;
}

// The check behind one finding: the total, the length of use, or one order.
export function findCheck(
  view: OpioidView,
  part: OpioidCheck["part"],
  medicationId: string | null = null,
): OpioidCheck | undefined {
  return view.checks?.find((item) => item.part === part && item.medication_id === medicationId);
}

// "15" or "22.5": a total never shows a trailing ".0".
export function amount(value: number): string {
  return Number.isInteger(value) ? String(value) : value.toFixed(1);
}

// How many things in the section still need a person.
export function attention(view: OpioidView): number {
  if (view.attention !== undefined) return view.attention;
  return (
    (view.level === "below" ? 0 : 1) +
    (view.overlap ? 1 : 0) +
    (view.duration?.over ? 1 : 0) +
    view.uncounted.length
  );
}

export function totalLine(view: OpioidView): string {
  if (view.level === "high") return `Above the high-dose mark of ${amount(view.high_above)}`;
  if (view.level === "caution") return `At or above the reassess mark of ${amount(view.caution_at)}`;
  return `Below the reassess mark of ${amount(view.caution_at)}`;
}

export function Opioids({ view, onEvidence, onCheck, onClear, startOpen }: Props) {
  if (!view.applies) return null;
  const toCheck = attention(view);
  const total = findCheck(view, "total");
  const length = findCheck(view, "duration");

  function chip(page: number, name: string, text = "", id: string | null = null, named = false) {
    return (
      <button
        key={`${name}-${page}`}
        type="button"
        className="page-chip"
        onClick={() =>
          onEvidence({ medication_id: id, medication_name: name, page, source_text: text })
        }
      >
        {named ? <span className="drug-name">{name}, page {page}</span> : `Page ${page}`}
      </button>
    );
  }

  const levelPill = view.level === "high" ? "pill bad" : view.level === "caution" ? "pill warn" : "pill ok";

  return (
    <Fold
      id="section-opioids"
      className="opioids"
      startOpen={startOpen}
      head={
        <>
          <h3>Opioid and sedative safety</h3>
          <span className={toCheck ? "pill warn" : "pill ok"}>
            {countLine(toCheck, view.settled_checks ?? 0)}
          </span>
        </>
      }
    >
      <p className="findings-note">{view.note}</p>
      <ul>
        <li className={view.level === "below" || total?.settled ? "finding met" : "finding"}>
          <div className="finding-head">
            <span className={levelPill}>{amount(view.total_mme)} a day</span>
            <strong>{totalLine(view)}</strong>
          </div>
          <p>
            Opioid total per day, in morphine milligram equivalents.
            {view.as_needed_counted ? " An as-needed order is counted at the most it allows." : ""}
          </p>
          <table className="mme-table">
            <tbody>
              {view.lines.map((line) => (
                <tr key={line.medication_id}>
                  <th scope="row">
                    <span className="drug-name">{tallMan(line.medication_name)}</span> {line.dose}{" "}
                    {line.frequency}
                    {line.unreviewed ? <span className="event-meta"> (not yet reviewed)</span> : null}
                  </th>
                  <td>
                    {line.working} = <strong>{amount(line.mme)}</strong>
                  </td>
                  <td>{chip(line.page, line.medication_name, line.source_text, line.medication_id)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {total ? (
            <div className="value-line">
              <CheckButton check={total} onCheck={onCheck}
 onClear={onClear} />
            </div>
          ) : null}
        </li>
        {view.uncounted.map((item) => (
          <li
            key={`uncounted-${item.medication_id}`}
            className={
              findCheck(view, "uncounted", item.medication_id)?.settled ? "finding met" : "finding"
            }
          >
            <div className="finding-head">
              <span className="pill warn">Not counted</span>
              <strong>
                <span className="drug-name">{tallMan(item.medication_name)}</span> {item.dose ?? ""}{" "}
                {item.frequency ?? ""}: {item.reason}.
              </strong>
            </div>
            <p>The total above leaves this order out, so the true total may be higher.</p>
            <div className="value-line">
              {chip(item.page, item.medication_name, item.source_text, item.medication_id)}
              <CheckButton
                check={findCheck(view, "uncounted", item.medication_id)}
                onCheck={onCheck}
 onClear={onClear}
              />
            </div>
          </li>
        ))}
        {view.overlap
          ? view.sedatives.map((item) => (
              <li
                key={`sedative-${item.medication_id}`}
                className={
                  findCheck(view, "sedative", item.medication_id)?.settled
                    ? "finding met"
                    : "finding"
                }
              >
                <div className="finding-head">
                  <span className="pill bad">With a sedative</span>
                  <strong>
                    <span className="drug-name">{tallMan(item.medication_name)}</span> {item.dose ?? ""}{" "}
                    {item.frequency ?? ""} is a {item.kind}, on the same case as an opioid.
                  </strong>
                </div>
                <p>Taken together they add to drowsiness and slowed breathing.</p>
                <div className="value-line">
                  {chip(item.page, item.medication_name, item.source_text, item.medication_id, true)}
                  {[...view.lines, ...view.uncounted].map((line) =>
                    chip(line.page, line.medication_name, line.source_text, line.medication_id, true),
                  )}
                  <CheckButton
                    check={findCheck(view, "sedative", item.medication_id)}
                    onCheck={onCheck}
 onClear={onClear}
                  />
                </div>
              </li>
            ))
          : null}
        {view.duration ? (
          <li className={view.duration.over && !length?.settled ? "finding" : "finding met"}>
            <div className="finding-head">
              <span className={view.duration.over ? "pill warn" : "pill ok"}>
                {view.duration.days} days
              </span>
              <strong>
                {view.duration.over
                  ? `Opioid use runs ${view.duration.threshold} days or more`
                  : `Opioid use is under ${view.duration.threshold} days`}
              </strong>
            </div>
            <p>
              From {eventDate(view.duration.first_date)} to {eventDate(view.duration.last_date)},{" "}
              {view.duration.still_taking ? "the latest dated page" : "the last stop"}.
            </p>
            <div className="value-line">
              {chip(view.duration.first_page, "First opioid")}
              <CheckButton check={length} onCheck={onCheck}
 onClear={onClear} />
            </div>
          </li>
        ) : null}
        {view.over_time.length > 1 ? (
          <li className="finding met">
            <div className="finding-head">
              <strong>
                {view.peak
                  ? `The total was higher before: ${amount(view.peak.total_mme)} a day on ${eventDate(view.peak.date)}`
                  : "The total over time"}
              </strong>
            </div>
            <ol className="mme-steps">
              {view.over_time.map((step) => (
                <li key={step.date} className={view.peak?.date === step.date ? "peak" : undefined}>
                  <span className="when">{eventDate(step.date)}</span>
                  <strong>{amount(step.total_mme)} a day</strong>
                  {chip(step.pages[0], "Opioid total")}
                </li>
              ))}
            </ol>
          </li>
        ) : null}
      </ul>
    </Fold>
  );
}
