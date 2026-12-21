import { useEffect, useRef, useState } from "react";
import { formatDate } from "../lib/format";
import type { Evidence, PatientNameOption, PatientNameView } from "../types";

export type OnPatientName = (
  action: "set" | "undo",
  name?: string,
  also?: string[],
) => Promise<void>;

// "Confirm Marisol Ray" for the name as read, "Use Marisol Reyes" for another.
export function optionLabel(option: PatientNameOption): string {
  return `${option.source === "read" ? "Confirm" : "Use"} ${option.value}`;
}

// Who chose the name and when: "Corrected by Noor Nurse, Dec 18, 2026".
export function decidedLine(view: PatientNameView): string {
  const decision = view.decision;
  if (!decision) return "";
  const word = decision.action === "confirmed" ? "Confirmed" : "Corrected";
  const read =
    decision.action === "corrected"
      ? decision.read
        ? `. The software read ${decision.read}`
        : ". The software found no name"
      : "";
  return `${word} by ${decision.by_name || decision.by}, ${formatDate(decision.at.slice(0, 10))}${read}.`;
}

// The headline for each state of the name.
export function nameTitle(view: PatientNameView): string {
  if (view.status === "check") return "Check the patient's name";
  if (view.status === "missing") return "No patient name was found in this packet";
  return "Patient name";
}

// The patient's name for this packet: how it was read, why it may need a
// look, and the names a reviewer can choose. One click confirms or picks a
// name, a typed name corrects it, and every choice can be undone.
export function PatientName({
  view,
  canReview,
  onChoose,
  onEvidence,
}: {
  view: PatientNameView;
  canReview: boolean;
  onChoose: OnPatientName;
  onEvidence: (evidence: Evidence) => void;
}) {
  const waiting = view.status === "check" || view.status === "missing";
  const [changing, setChanging] = useState(false);
  const [typed, setTyped] = useState("");
  const [also, setAlso] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const changeButton = useRef<HTMLButtonElement>(null);
  const open = canReview && (waiting || changing);
  const section = useRef<HTMLElement>(null);
  const wasChanging = useRef(false);

  // Opening the choices unmounts the button that was pressed. Focus goes to
  // the first choice, so a keyboard user is not sent back to the page start.
  useEffect(() => {
    if (changing && !wasChanging.current) {
      section.current
        ?.querySelector<HTMLElement>(".patient-name-choices button, .patient-name-choices input")
        ?.focus();
    }
    wasChanging.current = changing;
  }, [changing]);

  // After a choice or an undo the pressed button is gone too. Focus stays in
  // this box, on the next thing a person would do here.
  function keepFocus() {
    requestAnimationFrame(() => {
      const box = section.current;
      if (!box || box.contains(document.activeElement)) return;
      (box.querySelector<HTMLElement>("button.btn.quiet") || box).focus();
    });
  }
  const others = view.read_the_same;

  async function run(action: "set" | "undo", name?: string) {
    if (busy) return;
    setBusy(true);
    setFailure(null);
    try {
      const picked = action === "set" && also ? others.map((item) => item.case_id) : [];
      await onChoose(action, name, picked);
      setChanging(false);
      setTyped("");
      setAlso(false);
      keepFocus();
    } catch (err) {
      const why = err instanceof Error ? err.message : "";
      setFailure(`The name was not saved. ${why || "Try again."}`);
    } finally {
      setBusy(false);
    }
  }

  function close() {
    setChanging(false);
    setFailure(null);
    // Focus goes back to the button that opened the choices.
    requestAnimationFrame(() => changeButton.current?.focus());
  }

  const show = (page: number | null | undefined, source: string | undefined) => {
    if (page) {
      onEvidence({ medication_id: null, medication_name: "Patient", page, source_text: source || "" });
    }
  };

  // A clear name needs nobody. It takes one line beside the heading: how it
  // was read or who chose it, and the way to change it.
  if (!waiting && !changing) {
    return (
      <span className={`patient-name-inline ${view.status}`} ref={section} tabIndex={-1}>
        {view.status === "decided" ? (
          <span className="patient-name-how">{decidedLine(view)}</span>
        ) : null}
        {canReview && view.status === "decided" ? (
          <button type="button" className="btn quiet" disabled={busy} onClick={() => run("undo")}>
            Undo name choice
          </button>
        ) : null}
        {canReview ? (
          <button
            type="button"
            className="btn quiet"
            ref={changeButton}
            onClick={() => setChanging(true)}
          >
            Change name
          </button>
        ) : null}
        {failure ? (
          <span className="reasons" role="alert">
            {failure}
          </span>
        ) : null}
      </span>
    );
  }

  return (
    <section
      className={`patient-name ${view.status}`}
      aria-label="Patient name"
      ref={section}
      tabIndex={-1}
    >
      <div className="patient-name-line">
        <span className="patient-name-title">{nameTitle(view)}</span>
        {view.read ? (
          <span className="patient-name-how">
            {view.read.how[0].toUpperCase() + view.read.how.slice(1)}.
          </span>
        ) : null}
        {view.read?.page ? (
          <button
            type="button"
            className="page-chip"
            onClick={() => show(view.read?.page, view.read?.source_text)}
          >
            Page {view.read.page}
          </button>
        ) : null}
      </div>

      {view.status === "check" ? (
        <ul className="patient-name-reasons">
          {view.reasons.map((reason) => (
            <li key={reason}>{reason}</li>
          ))}
        </ul>
      ) : null}
      {waiting && !canReview ? (
        <p className="patient-name-note">A nurse or doctor can confirm or correct the name.</p>
      ) : null}

      {open ? (
        <div className="patient-name-choices">
          {view.options.length > 0 ? (
            <ul>
              {view.options.map((option) => (
                <li key={option.value}>
                  <button
                    type="button"
                    className="btn"
                    disabled={busy}
                    onClick={() => run("set", option.value)}
                  >
                    {optionLabel(option)}
                  </button>
                  <span className="patient-name-how">{option.note}</span>
                  {option.page ? (
                    <button
                      type="button"
                      className="page-chip"
                      onClick={() => show(option.page, option.source_text)}
                    >
                      Page {option.page}
                    </button>
                  ) : null}
                </li>
              ))}
            </ul>
          ) : null}
          <form
            className="patient-name-typed"
            onSubmit={(event) => {
              event.preventDefault();
              if (typed.trim()) run("set", typed.trim());
            }}
          >
            <label className="named-field">
              <span>{view.options.length > 0 ? "Or type the patient's name" : "Type the patient's name"}</span>
              <input
                value={typed}
                maxLength={80}
                autoComplete="off"
                onChange={(event) => setTyped(event.target.value)}
              />
            </label>
            <button type="submit" className="btn" disabled={busy || typed.trim().length < 2}>
              Use typed name
            </button>
            {changing && !waiting ? (
              <button type="button" className="btn quiet" onClick={close}>
                Cancel
              </button>
            ) : null}
          </form>
          {others.length > 0 ? (
            <label className="patient-name-also">
              <input type="checkbox" checked={also} onChange={(event) => setAlso(event.target.checked)} />
              <span>
                Also use the name on {others.length} other{" "}
                {others.length === 1 ? "packet" : "packets"} where the same name was read (
                {others
                  .slice(0, 3)
                  .map((item) => item.title)
                  .join(", ")}
                {others.length > 3 ? ` and ${others.length - 3} more` : ""})
              </span>
            </label>
          ) : null}
        </div>
      ) : null}
      {failure ? (
        <p className="reasons" role="alert">
          {failure}
        </p>
      ) : null}
    </section>
  );
}
