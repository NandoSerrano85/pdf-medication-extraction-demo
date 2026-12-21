import { tallMan } from "./tallMan";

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

// 75.4 seconds reads as 1:15.
export function formatClock(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return "0:00";
  const whole = Math.floor(seconds);
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, "0")}`;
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

// A value as a person should read it: dates with the month spelled out, and
// look-alike drug names in tall man letters.
export function fieldText(field: string, raw: string | null, normalized: string | null): string {
  const value = normalized || raw || "";
  if (field === "start_date") return formatDate(value);
  if (field === "medication_name") return tallMan(value);
  return value;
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

// What the text in the box will turn into when it is saved. Nothing is said
// while the answer is for older text, or when the text is saved as typed.
export function previewLine(
  field: string,
  typed: string,
  preview: { value: string; normalized: string | null } | null,
): string {
  const value = typed.trim();
  if (!preview || preview.value !== value) return "";
  const label = (FIELD_LABELS[field] || "value").toLowerCase();
  if (preview.normalized === null) {
    return field === "start_date"
      ? "This is not read as a date. It will be saved exactly as typed. "
      : `This is not read as a ${label}. It will be saved exactly as typed. `;
  }
  const saved = fieldText(field, null, preview.normalized);
  return saved === value ? "" : `Will be saved as ${saved}. `;
}
