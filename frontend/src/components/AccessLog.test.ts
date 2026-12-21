import { describe, expect, it } from "vitest";
import { describeAccess } from "./AccessLog";

const base = { ts: "", role: null, case_id: null, page: null, detail: null };

describe("describeAccess", () => {
  it("names the user, case, and page of a view", () => {
    expect(
      describeAccess({ ...base, user: "nurse", action: "view_page", case_id: "case-a", page: 3 }),
    ).toBe("nurse viewed case-a page 3");
  });
  it("says what a refusal was for", () => {
    expect(describeAccess({ ...base, user: "adjuster", action: "denied", detail: "review" })).toBe(
      "adjuster was refused (review)",
    );
  });
});

describe("describeAccess, sign-in and log entries", () => {
  it("shows the address a sign-in came from", () => {
    expect(describeAccess({ ...base, user: "nurse", action: "login", addr: "203.0.113.9" })).toBe(
      "nurse signed in from 203.0.113.9",
    );
    expect(describeAccess({ ...base, user: "nurse", action: "login" })).toBe("nurse signed in");
  });
  it("tells an idle sign-out from one the person asked for", () => {
    expect(describeAccess({ ...base, user: "nurse", action: "logout", detail: "idle" })).toBe(
      "nurse was signed out after no activity",
    );
  });
  it("names highlight lookups, log reads and sessions ended by an operator", () => {
    expect(
      describeAccess({ ...base, user: "nurse", action: "locate", case_id: "case-a", page: 2 }),
    ).toBe("nurse looked up a value on case-a page 2");
    expect(describeAccess({ ...base, user: "admin", action: "view_access_log" })).toBe(
      "admin read the access log",
    );
    expect(describeAccess({ ...base, user: null, action: "sessions_ended", detail: "nurse" })).toBe(
      "open sessions were ended for nurse",
    );
  });
});
