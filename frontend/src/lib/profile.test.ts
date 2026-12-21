import { describe, expect, it } from "vitest";
import { abilities, idleText, initials, roleName } from "./profile";

describe("profile helpers", () => {
  it("makes initials from the first and last name", () => {
    expect(initials("Noor Nurse")).toBe("NN");
    expect(initials("ada maria okafor")).toBe("AO");
    expect(initials("Admin")).toBe("A");
    expect(initials("  ")).toBe("?");
  });

  it("names a role in plain words, and a new role by its own name", () => {
    expect(roleName("clinician")).toBe("Clinical reviewer");
    expect(roleName("auditor")).toBe("Auditor");
  });

  it("says what a person can and cannot do", () => {
    const adjuster = abilities({ permissions: ["view", "route", "upload"] });
    expect(adjuster.can).toHaveLength(3);
    expect(adjuster.cannot).toEqual([
      "Change the values read from a packet",
      "Read the access log",
    ]);
    expect(abilities({ permissions: ["view", "review", "route", "upload", "access_log"] }).cannot).toEqual([]);
  });

  it("writes the idle limit in minutes when it is whole", () => {
    expect(idleText(900)).toBe("15 minutes");
    expect(idleText(60)).toBe("1 minute");
    expect(idleText(90)).toBe("90 seconds");
  });
});
