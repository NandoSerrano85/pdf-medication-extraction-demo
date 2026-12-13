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
