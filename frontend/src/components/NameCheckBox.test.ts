import { describe, expect, it } from "vitest";
import type { NameCheck } from "../types";
import { doseWords, offered } from "./NameCheckBox";

function check(extra: Partial<NameCheck> = {}): NameCheck {
  return {
    medication_id: "wanfakin-p1",
    page: 1,
    source: "handwriting",
    settled: false,
    read: "wanfakin",
    on_list: false,
    dose: "5 mg",
    dose_fit: "unknown",
    level: "warn",
    message: "",
    candidates: [
      { name: "warfarin", likeness: 0.75, dose: "fits" },
      { name: "venlafaxine", likeness: 0.65, dose: "outside" },
    ],
    ...extra,
  };
}

describe("name check", () => {
  it("offers only the names the dose does not rule out", () => {
    expect(offered(check())).toEqual(["warfarin"]);
  });

  it("offers nothing once a person has settled the name", () => {
    expect(offered(check({ settled: true }))).toEqual([]);
    expect(offered(check({ level: "ok" }))).toEqual([]);
  });

  it("says in plain words whether the dose fits", () => {
    expect(doseWords("fits")).toBe("dose fits");
    expect(doseWords("outside")).toBe("dose does not fit");
    expect(doseWords("unknown")).toBe("no dose range on file");
  });
});
