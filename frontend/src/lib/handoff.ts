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

// The clipboard calls this needs. navigator.clipboard in a browser.
export interface ClipboardLike {
  writeText(text: string): Promise<void>;
  write?(items: ClipboardItem[]): Promise<void>;
}

export type CopyResult = "copied" | "not_logged" | "blocked";

// Copies text only after the copy has been written to the access log. If
// the log entry cannot be saved, nothing reaches the clipboard.
//
// Where the browser allows it, the copy is started inside the click and
// handed its text once the log entry is saved. Safari refuses a copy that
// starts after a wait, so waiting first and copying second would fail there.
export async function copyLogged(
  text: string,
  log: () => Promise<void>,
  clipboard: ClipboardLike,
): Promise<CopyResult> {
  const recorded = log();
  try {
    if (clipboard.write && typeof ClipboardItem !== "undefined") {
      const body = recorded.then(() => new Blob([text], { type: "text/plain" }));
      // Reported below. This only stops a second, unhandled report.
      body.catch(() => undefined);
      await clipboard.write([new ClipboardItem({ "text/plain": body })]);
    } else {
      await recorded;
      await clipboard.writeText(text);
    }
    return "copied";
  } catch {
    const logged = await recorded.then(
      () => true,
      () => false,
    );
    return logged ? "blocked" : "not_logged";
  }
}

// "Copied 3 medications at 2:14 PM. 1 held back was not included."
export function exportLine(how: "Copied" | "Downloaded", packet: HandoffPacket, when: Date): string {
  const count = packet.ready.length;
  const time = when.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
  const held = packet.held.length ? ` ${packet.held.length} held back, not included.` : "";
  return `${how} ${count} ${count === 1 ? "medication" : "medications"} for the ${packet.label.toLowerCase()} at ${time}.${held}`;
}
