import type { User } from "../types";

// One or two letters for the round button that opens the account menu.
export function initials(name: string): string {
  const words = name.trim().split(/\s+/).filter(Boolean);
  if (words.length === 0) return "?";
  const first = words[0][0];
  const last = words.length > 1 ? words[words.length - 1][0] : "";
  return (first + last).toUpperCase();
}

const ROLE_NAMES: Record<string, string> = {
  adjuster: "Adjuster",
  clinician: "Clinical reviewer",
  doctor: "Doctor",
  admin: "Admin",
};

export function roleName(role: string): string {
  return ROLE_NAMES[role] || role.charAt(0).toUpperCase() + role.slice(1);
}

// What each permission lets a person do, in plain words, in a fixed order.
const CAN: [string, string][] = [
  ["view", "Open packets, pages and rule findings"],
  ["review", "Confirm, change or mark wrong the values read from a packet"],
  ["route", "Send a request to clinical review or mark its evidence ready"],
  ["upload", "Add a document"],
  ["prior_auth", "Prepare a prior authorization request for the insurer"],
  ["write_order", "Write a new medication order, and change or remove it"],
  ["sign_off", "Give the final sign-off on a medication list"],
  ["clear_warning", "Clear a medication history or opioid warning, with a reason"],
  ["own_prescriptions", "Confirm or dispute the medications that name you as prescriber"],
  ["access_log", "Read the access log"],
  ["assign", "See every patient and choose who else sees each one"],
];
const CANNOT: [string, string][] = [
  ["review", "Change the values read from a packet"],
  ["route", "Decide where a request goes next"],
  ["upload", "Add a document"],
  ["access_log", "Read the access log"],
];

export function abilities(
  user: Pick<User, "permissions"> & Partial<Pick<User, "sees_all">>,
): { can: string[]; cannot: string[] } {
  const can = CAN.filter(([key]) => user.permissions.includes(key)).map(([, text]) => text);
  const cannot = CANNOT.filter(([key]) => !user.permissions.includes(key)).map(([, text]) => text);
  if (user.sees_all === false) cannot.unshift("See a patient who is not assigned to you");
  else if (user.sees_all && !user.permissions.includes("assign")) can.push("See every patient");
  return { can, cannot };
}

// "15 minutes", "1 minute", "90 seconds".
export function idleText(seconds: number): string {
  if (seconds % 60 !== 0) return `${seconds} seconds`;
  const minutes = seconds / 60;
  return `${minutes} ${minutes === 1 ? "minute" : "minutes"}`;
}
