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

export function displayValue(raw: string | null, normalized: string | null): string {
  return normalized || raw || "—";
}
