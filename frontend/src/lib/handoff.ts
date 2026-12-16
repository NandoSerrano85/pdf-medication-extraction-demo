import type { HandoffPacket } from "../types";
import { fieldText } from "./format";

// "3 of 4 ready" in the words the header pill uses.
export function readyLine(packet: HandoffPacket): string {
  const total = packet.ready.length + packet.held.length;
  if (total === 0) return "Nothing to send";
  if (packet.held.length === 0) return total === 1 ? "1 ready" : `All ${total} ready`;
  return `${packet.ready.length} of ${total} ready`;
}

export function valueText(key: string, value: string | null | undefined): string {
  if (!value) return "Not in the document";
  return fieldText(key, value, null);
}

// Plain text for pasting into a portal, a fax cover, or an e-mail. Only the
// medications that are ready go in. What is held back is counted, not listed,
// so a half-checked value cannot be pasted by accident.
export function handoffText(packet: HandoffPacket, title: string): string {
  const lines = [`For the ${packet.label.toLowerCase()}: ${title}`, ""];
  for (const fact of packet.facts) lines.push(`${fact.label}: ${fact.value}`);
  if (packet.facts.length) lines.push("");
  packet.ready.forEach((item, index) => {
    const [name, ...rest] = packet.fields;
    lines.push(`${index + 1}. ${valueText(name.key, item.values[name.key])}`);
    for (const field of rest) {
      lines.push(`   ${field.label}: ${valueText(field.key, item.values[field.key])}`);
    }
    if (packet.cites_page && item.page) lines.push(`   Source: page ${item.page}`);
  });
  if (packet.ready.length === 0) lines.push("No medications are ready to send yet.");
  if (packet.held.length) {
    lines.push("");
    lines.push(
      `${packet.held.length} more ${packet.held.length === 1 ? "medication is" : "medications are"} still being checked and not listed here.`,
    );
  }
  return lines.join("\n");
}

// "Copied 3 medications at 2:14 PM. 1 held back was not included."
export function exportLine(how: "Copied" | "Downloaded", packet: HandoffPacket, when: Date): string {
  const count = packet.ready.length;
  const time = when.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
  const held = packet.held.length ? ` ${packet.held.length} held back, not included.` : "";
  return `${how} ${count} ${count === 1 ? "medication" : "medications"} for the ${packet.label.toLowerCase()} at ${time}.${held}`;
}
