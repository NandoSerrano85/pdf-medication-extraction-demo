import { describe, expect, it } from "vitest";
import {
  accountActions,
  accountLine,
  changeDone,
  removedLine,
  removeFacts,
  roleChangeFacts,
  shownOnce,
} from "./Accounts";
import { describeAccess } from "./AccessLog";
import { codeDigits, recoveryTyped } from "./Login";
import { recoveryLine, usedRecoveryLine } from "./RecoveryCodes";

describe("sign-in code", () => {
  it("keeps six digits of whatever was typed or pasted", () => {
    expect(codeDigits("123 456")).toBe("123456");
    expect(codeDigits("12-34-56-78")).toBe("123456");
    expect(codeDigits("abc")).toBe("");
  });

  it("says how each account signs in", () => {
    const account = { username: "nurse", name: "Noor Nurse", role: "clinician", locked: false };
    expect(accountLine({ ...account, second_step: true })).toBe(
      "Noor Nurse, Clinical reviewer, password and code",
    );
    expect(accountLine({ ...account, second_step: false, locked: true })).toBe(
      "Noor Nurse, Clinical reviewer, password only, locked after failed sign-ins",
    );
    expect(accountLine({ ...account, second_step: true, disabled: true })).toBe(
      "Noor Nurse, Clinical reviewer, password and code, turned off",
    );
  });

  it("shows a new password or secret once, and only what was made", () => {
    expect(shownOnce({ username: "dana" })).toEqual([]);
    expect(shownOnce({ username: "dana", password: "p", totp_secret: "S" })).toEqual([
      "Password: p",
      "Authenticator secret: S",
    ]);
  });
});

describe("managing accounts", () => {
  const nurse = {
    username: "nina",
    name: "Nina Nurse",
    role: "clinician",
    locked: false,
    second_step: true,
    sees_all: false,
    assigned: 3,
    recovery_codes: 1,
  };

  it("offers a role change and removal for anyone but yourself", () => {
    expect(accountActions(nurse, "boss")).toEqual([
      "reset_password", "reset_code", "all_patients", "set_role", "disable", "remove",
    ]);
    const mine = accountActions({ ...nurse, role: "admin" }, "nina");
    expect(mine).toEqual(["reset_password", "reset_code"]);
    expect(accountActions({ ...nurse, disabled: true }, "boss")).toEqual(["enable", "remove"]);
    expect(accountActions({ ...nurse, disabled: true }, "nina")).toEqual(["enable"]);
  });

  it("says how many recovery codes are left, only where a code is used", () => {
    expect(accountLine(nurse)).toContain("password and code, 1 unused recovery code,");
    expect(accountLine({ ...nurse, recovery_codes: 0 })).toContain("no unused recovery codes");
    expect(accountLine({ ...nurse, second_step: false })).not.toContain("recovery");
  });

  it("says what a role change does before it is made", () => {
    expect(roleChangeFacts(nurse, "doctor")).toEqual([
      "They keep the 3 patients assigned to them.",
      "They will be signed out. What they already signed stays in the change log as Clinical reviewer.",
    ]);
    expect(roleChangeFacts(nurse, "admin")[1]).toBe(
      "The 3 patients assigned to them will be taken off.",
    );
    expect(roleChangeFacts({ ...nurse, role: "admin", assigned: 0 }, "doctor")[0]).toBe(
      "They will see no patient until you assign one to them.",
    );
  });

  it("says what a removal does, and what it did", () => {
    const facts = removeFacts({ ...nurse, assigned: 1 });
    expect(facts[0]).toContain("cannot be undone");
    expect(facts[1]).toBe("The 1 patient assigned to them will have to be assigned to someone else.");
    expect(facts[2]).toContain("under Nina Nurse");
    expect(removeFacts({ ...nurse, assigned: 0 })[1]).toBe("No patient is assigned to them.");
    expect(changeDone({ username: "nina", name: "Nina Nurse", unassigned: 1 })).toBe(
      'The account nina (Nina Nurse) was removed. What they signed is still in the change log. 1 patient taken off them: assign it to someone else under "Who sees which patient".',
    );
    expect(changeDone({ username: "nina", role: "doctor", was: "clinician" })).toBe(
      "nina is now Doctor (was Clinical reviewer) and was signed out.",
    );
    expect(changeDone({ username: "nina", password: "p" })).toBeNull();
    expect(
      removedLine({
        username: "nina", name: "Nina Nurse", role: "clinician",
        removed_at: "2026-12-19T19:00:00+00:00", removed_by: "boss",
      }),
    ).toBe("Nina Nurse, Clinical reviewer, removed 2026-12-19 by boss");
  });

  it("reads a recovery code however it is typed", () => {
    expect(recoveryTyped(" K7MWP-3xq9d ")).toBe("k7mwp3xq9d");
    expect(recoveryLine(0)).toBe("You have no recovery codes yet.");
    expect(recoveryLine(1)).toBe("You have 1 unused recovery code.");
    expect(usedRecoveryLine(0)).toContain("That was your last one.");
    expect(usedRecoveryLine(5)).toContain("You have 5 unused codes left.");
  });

  it("puts the new account events in the access log in plain words", () => {
    const entry = { ts: "", user: "boss", role: "admin", case_id: null, page: null };
    expect(
      describeAccess({ ...entry, action: "account_role_changed", detail: "nina: doctor" }),
    ).toBe("boss changed the role of nina to Doctor");
    expect(describeAccess({ ...entry, action: "account_removed", detail: "nina" })).toBe(
      "boss removed the account nina",
    );
    expect(describeAccess({ ...entry, action: "login", detail: "recovery code" })).toBe(
      "boss signed in with a recovery code",
    );
  });
});
