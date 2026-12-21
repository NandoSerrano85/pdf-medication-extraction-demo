// Idle sign-out, decided in the browser as well as on the server. The server
// ends a session that sends no request for the idle time. The browser also
// has to act, or a case would stay on an unattended screen.

export type IdleStep = "sign-out" | "keep-alive" | "wait";

// How often the browser tells the server the person is still working.
export const KEEP_ALIVE_MS = 60_000;

export function idleStep(
  now: number,
  lastActivity: number,
  lastContact: number,
  idleSeconds: number,
): IdleStep {
  if (now - lastActivity >= idleSeconds * 1000) return "sign-out";
  // Reading and scrolling send nothing to the server. Without a keep-alive it
  // would sign out someone who is plainly still there.
  if (lastActivity > lastContact && now - lastContact >= KEEP_ALIVE_MS) return "keep-alive";
  return "wait";
}

export function idleNotice(idleSeconds: number): string {
  const minutes = Math.round(idleSeconds / 60);
  return `You were signed out after ${minutes} minute${minutes === 1 ? "" : "s"} without activity.`;
}
