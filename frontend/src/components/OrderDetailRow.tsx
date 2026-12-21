import type { Evidence, OrderDetail } from "../types";

const LABELS: [keyof OrderDetail, string][] = [
  ["route", "Route"],
  ["form", "Form"],
  ["quantity", "Quantity"],
  ["refills", "Refills"],
  ["days_supply", "Days supply"],
  ["ndc", "NDC"],
];

// "Route: by mouth", "Refills: 3 (line below)", in a fixed order.
export function detailParts(detail: OrderDetail): string[] {
  return LABELS.filter(([key]) => detail[key]).map(([key, label]) => {
    const below = detail.from_line_below.includes(key) ? " (line below)" : "";
    return `${label}: ${detail[key]}${below}`;
  });
}

interface Props {
  detail: OrderDetail | undefined;
  note: string;
  name: string;
  medicationId: string;
  onEvidence: (evidence: Evidence) => void;
}

// What else the order's line says. Read-only: there is nothing to confirm.
export function OrderDetailRow({ detail, note, name, medicationId, onEvidence }: Props) {
  if (!detail) return null;
  const parts = detailParts(detail);
  if (parts.length === 0) return null;
  return (
    <div className="field-row order-details" title={note}>
      <div className="field-label">Also on the line</div>
      <div className="value-line">
        <span>{parts.join(" · ")}</span>
        {detail.page ? (
          <button
            type="button"
            className="page-chip"
            onClick={() =>
              onEvidence({
                medication_id: medicationId,
                medication_name: name,
                page: detail.page as number,
                source_text: detail.line_below || detail.source_text,
              })
            }
          >
            Page {detail.page}
          </button>
        ) : null}
        <span
          className="event-meta"
          tabIndex={0}
          data-tip="Read from the same line for reference. Nobody confirms these details, they are never flagged, and they are not sent to the insurer or the pharmacy."
          aria-description="Read from the same line for reference. Nobody confirms these details, they are never flagged, and they are not sent to the insurer or the pharmacy."
        >
          Not reviewed
        </span>
      </div>
    </div>
  );
}
