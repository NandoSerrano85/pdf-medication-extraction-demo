// Where the person is, as the part of the address after the #. A packet has
// its own address, so a nurse can send a doctor a link to it. The address
// holds the packet's neutral number and nothing else: never a patient's name,
// a search or text from a document. The part after # is not sent to the
// server, so it is not written to any server log either. Opening a link still
// needs a sign-in, and the server decides whether that person may see the
// packet.
export type Route =
  | { view: "home" }
  | { view: "find" }
  | { view: "profile" }
  | { view: "packet"; caseId: string };

// Packet numbers are letters, digits, dots, dashes and underscores.
const PACKET = /^#\/packet\/([A-Za-z0-9._-]{1,120})$/;

export function parseRoute(hash: string): Route {
  const found = PACKET.exec(hash);
  if (found) return { view: "packet", caseId: found[1] };
  if (hash === "#/packets") return { view: "find" };
  if (hash === "#/profile") return { view: "profile" };
  return { view: "home" };
}

export function routeHash(route: Route): string {
  if (route.view === "packet") return `#/packet/${route.caseId}`;
  if (route.view === "find") return "#/packets";
  if (route.view === "profile") return "#/profile";
  return "#/";
}

// The full link to a packet, for copying.
export function packetLink(origin: string, path: string, caseId: string): string {
  return `${origin}${path}${routeHash({ view: "packet", caseId })}`;
}
