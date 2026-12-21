import type { ReactNode } from "react";
import { plainWritten, sendLine, unassigned } from "../lib/people";
import type { Cited, Evidence, People, SendProgress } from "../types";

// What is ready to send, on one line. The insurance and the pharmacy usually
// wait on the same medications, and then one sentence covers both.
export function sendSummary(insurance: SendProgress, pharmacy: SendProgress): string[] {
  const forInsurance = sendLine(insurance);
  const forPharmacy = sendLine(pharmacy);
  if (forInsurance === forPharmacy) return [forInsurance];
  return [`Insurance: ${forInsurance}`, `Pharmacy: ${forPharmacy}`];
}

// Who this packet connects, as four cards across the top of the packet:
// the patient, the doctors who wrote the orders, the insurer, and what is
// ready to send. Every written name opens the page it was read from.
export function Connections({
  people,
  medicationIds,
  nameToCheck,
  nameAbove = false,
  onEvidence,
  onInsurance,
  share,
  children,
}: {
  people: People;
  // Every medication read from the packet, to count the ones no doctor ordered.
  medicationIds: string[];
  // The name is unclear and nobody has chosen yet.
  nameToCheck: boolean;
  // On a phone a pinned strip just above already gives the name and date of
  // birth, so they are not said twice.
  nameAbove?: boolean;
  onEvidence: (evidence: Evidence) => void;
  onInsurance: () => void;
  // The button that copies a link to this packet.
  share?: ReactNode;
  // The name's own controls: Change name under the name, or the choices
  // while the name needs a person.
  children?: ReactNode;
}) {
  const show = (fact: Cited | null) => {
    if (fact && fact.page) {
      onEvidence({
        medication_id: null,
        medication_name: "",
        page: fact.page,
        source_text: fact.source_text,
      });
    }
  };
  const { patient, doctors, insurance, pharmacy } = people;
  const noDoctor = unassigned(medicationIds, doctors);

  return (
    <section className="connections" aria-label="Who this packet connects">
      <div className="who-card patient">
        <p className="who-label">Patient</p>
        {nameAbove ? null : (
          <h2>
            {patient.name ? (
              <button
                type="button"
                className="name"
                disabled={!patient.name.page}
                title={patient.name.page ? "Show where the name was read" : undefined}
                onClick={() => show(patient.name)}
              >
                {patient.name.value}
              </button>
            ) : (
              <span className="name absent">Not named on the packet</span>
            )}
          </h2>
        )}
        {nameToCheck && !nameAbove ? <p className="to-check">Name to check</p> : null}
        <p className="detail">
          {nameAbove && patient.date_of_birth ? null : patient.date_of_birth ? (
            <button type="button" onClick={() => show(patient.date_of_birth)}>
              Born {plainWritten(patient.date_of_birth.value)}
            </button>
          ) : (
            <span>No date of birth written</span>
          )}
          {patient.record_number ? (
            <button type="button" onClick={() => show(patient.record_number)}>
              Record {patient.record_number.value}
            </button>
          ) : null}
        </p>
        <div className="who-actions">
          {children}
          {share}
        </div>
      </div>

      <div className="who-card">
        <p className="who-label">{doctors.length === 1 ? "Doctor" : "Doctors"}</p>
        {doctors.length === 0 ? <p className="absent">None read from the packet</p> : null}
        {doctors.map((doctor) => (
          <button
            key={doctor.key}
            type="button"
            className="fact"
            disabled={!doctor.page}
            onClick={() =>
              onEvidence({
                medication_id: doctor.medication_ids[0] || null,
                medication_name: "",
                page: doctor.page,
                source_text: doctor.source_text || "",
              })
            }
          >
            <strong>{doctor.name}</strong>
            <span>
              {[
                doctor.requesting ? "made the request" : null,
                `${doctor.medication_ids.length} ${doctor.medication_ids.length === 1 ? "order" : "orders"}`,
              ]
                .filter(Boolean)
                .join(", ")}
            </span>
          </button>
        ))}
        {doctors.length > 0 && noDoctor > 0 ? (
          <p
            className="detail"
            title="The packet lists more medications than the doctors' orders add up to. These have no prescriber written beside them."
          >
            {noDoctor} more {noDoctor === 1 ? "medication has" : "medications have"} no prescriber written
          </p>
        ) : null}
      </div>

      <div className="who-card">
        <p className="who-label">Insurance</p>
        {insurance.insurer ? (
          <button type="button" className="fact" onClick={() => show(insurance.insurer)}>
            <strong>{plainWritten(insurance.insurer.value)}</strong>
          </button>
        ) : (
          <p className="absent">Insurer not written on the packet</p>
        )}
        {insurance.claim_number ? (
          <button type="button" className="fact" onClick={() => show(insurance.claim_number)}>
            <span>Claim {insurance.claim_number.value}</span>
          </button>
        ) : null}
      </div>

      <div className="who-card">
        <p className="who-label">To send</p>
        {sendSummary(insurance, pharmacy).map((line) => (
          <button key={line} type="button" className="fact" onClick={onInsurance} title={SEND_HINT}>
            <span>{line}</span>
          </button>
        ))}
      </div>
    </section>
  );
}

const SEND_HINT =
  "A medication is ready once a reviewer has confirmed what its recipient needs. Open the list to see which ones are held and why.";
