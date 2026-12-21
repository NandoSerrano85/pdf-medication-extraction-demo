import { describe, expect, it } from "vitest";
import { idleNotice, idleStep } from "./idle";

const MIN = 60_000;

describe("idleStep", () => {
  it("signs out once the idle time has passed with no activity", () => {
    expect(idleStep(15 * MIN, 0, 0, 900)).toBe("sign-out");
    expect(idleStep(15 * MIN - 1, 0, 0, 900)).toBe("wait");
  });
  it("tells the server about activity at most once a minute", () => {
    expect(idleStep(2 * MIN, 1.5 * MIN, 0, 900)).toBe("keep-alive");
    expect(idleStep(2 * MIN, 1.5 * MIN, 1.2 * MIN, 900)).toBe("wait");
  });
  it("does not keep a session alive when nobody touched the screen", () => {
    expect(idleStep(5 * MIN, 1 * MIN, 2 * MIN, 900)).toBe("wait");
  });
});

describe("idleNotice", () => {
  it("says how long the wait was", () => {
    expect(idleNotice(900)).toBe("You were signed out after 15 minutes without activity.");
    expect(idleNotice(60)).toBe("You were signed out after 1 minute without activity.");
  });
});
