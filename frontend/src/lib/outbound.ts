import type { Outbound, OutboundDestination, SendRow } from "../types";
import { roleLabel } from "./changelog";
import { formatWhen } from "./format";

function meds(count: number): string {
  return count === 1 ? "1 medication" : `${count} medications`;
}

// "Dr. Luis Ortega, Doctor, Dec 19, 2:10 PM"
function whoWhen(row: SendRow): string {
  const role = roleLabel(row.role);
  return `${row.by}${role ? `, ${role}` : ""}, ${formatWhen(row.at)}`;
}

// Where sending to one recipient stands, in one or two sentences. It never
// says "sent" unless the other side accepted the newest try.
export function sendStatus(destination: OutboundDestination): string {
  const label = destination.label.toLowerCase();
  if (!destination.on) return destination.why_not || `Sending to the ${label} is turned off.`;
  const last = destination.last;
  if (!last) return `Nothing has been sent to the ${label} yet. It would go to ${destination.host}.`;
  if (last.status === "failed") {
    const tries = last.tries === 1 ? "Tried once" : `Tried ${last.tries} times`;
    return `Not sent: ${last.what}. ${last.detail} ${tries}, last by ${whoWhen(last)}.`;
  }
  const since = destination.up_to_date
    ? "Nothing has changed since."
    : `The list has changed since. Send it again to update the ${label}.`;
  return `Sent ${last.what} by ${whoWhen(last)}. ${since}`;
}

// The question asked before anything leaves the app. It names the patient,
// how much goes and where to.
export function sendQuestion(destination: OutboundDestination, patient: string | null): string {
  const whose = patient ? ` for ${patient}` : "";
  const held = destination.held ? ` ${meds(destination.held)} held back will not be sent.` : "";
  const requests = destination.requests
    ? ` and ${destination.requests === 1 ? "1 prior authorization request" : `${destination.requests} prior authorization requests`}`
    : "";
  return `Send ${meds(destination.ready)}${requests}${whose} to the ${destination.label.toLowerCase()} at ${destination.host}?${held}`;
}

export function sendLabel(destination: OutboundDestination): string {
  const label = destination.label.toLowerCase();
  if (destination.last?.status === "failed") return `Try sending to the ${label} again`;
  return destination.last ? `Send to the ${label} again` : `Send to the ${label}`;
}

// The line at the top of the hand-off screen.
export function outboundNote(outbound: Outbound | undefined, fallback: string): string {
  if (!outbound?.on) return fallback;
  const names = outbound.destinations
    .filter((item) => item.on)
    .map((item) => `the ${item.label.toLowerCase()}`);
  const list =
    names.length > 1 ? `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}` : names[0];
  return `Each list is what goes to that recipient. Sending is set up for ${list}. Nothing leaves until someone presses Send, and every send is signed in the change log.`;
}

// One row of the send log, readable on its own.
export function sendLine(row: SendRow): string {
  const outcome = row.status === "sent" ? "Sent" : "Not sent";
  const tries = row.tries > 1 ? ` after ${row.tries} tries` : "";
  return `${outcome}${tries}: ${row.what}, ${row.label.toLowerCase()}. ${row.detail} ${whoWhen(row)}.`;
}
