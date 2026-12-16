export function formatUsd(amount: number): string {
  if (!Number.isFinite(amount)) return "—";
  const abs = Math.abs(amount);
  const digits = abs > 0 && abs < 0.01 ? 4 : 2;
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  }).format(amount);
}

export function formatTokens(count: number): string {
  return new Intl.NumberFormat("en-US").format(count);
}

export const FIELD_LABELS: Record<string, string> = {
  medication_name: "Medication",
  dose: "Dose",
  frequency: "Frequency",
  start_date: "Start date",
  prescriber: "Prescriber",
};

// The words a reviewer sees for how a page was read.
export function pageKindLabel(kind: string): string {
  if (kind === "handwriting") return "Handwritten page";
  if (kind === "ocr") return "Scanned page";
  return "Typed page";
}

export function displayValue(raw: string | null, normalized: string | null): string {
  return normalized || raw || "—";
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

// 2019-08-14 reads as Aug 14, 2019. Anything else is shown as it is.
export function formatDate(value: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  if (!match) return value;
  const month = MONTHS[Number(match[2]) - 1];
  if (!month) return value;
  return `${month} ${Number(match[3])}, ${match[1]}`;
}

export function fieldText(field: string, raw: string | null, normalized: string | null): string {
  const value = normalized || raw || "";
  return field === "start_date" ? formatDate(value) : value;
}

// "start date not found" reads as "Start date not found."
export function sentence(text: string): string {
  const trimmed = text.trim();
  if (!trimmed) return "";
  const first = trimmed[0].toUpperCase() + trimmed.slice(1);
  return /[.!?]$/.test(first) ? first : `${first}.`;
}

// The reviewer's own clock, not UTC.
export function formatWhen(ts: string): string {
  const date = new Date(ts);
  if (Number.isNaN(date.getTime())) return ts;
  return date.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}
