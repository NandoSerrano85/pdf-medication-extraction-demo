import { describe, expect, it } from "vitest";
import type { PacketCheck } from "../types";
import { copyLine, hasFindings } from "./Packet";

const clean: PacketCheck = {
  note: "",
  page_count: 4,
  unique_pages: 4,
  patient: "Lena Chen",
  copies: [],
  copy_groups: [],
  near: [],
  other_patient: [],
  missing: [],
  attention: 0,
};

describe("packet check", () => {
  it("stays out of the way when the packet is clean", () => {
    expect(hasFindings(clean)).toBe(false);
  });

  it("shows when there are copies, even with nothing to check", () => {
    const copies = [{ page: 3, copy_of: 2, exact: false, added: [] }];
    expect(hasFindings({ ...clean, copies })).toBe(true);
    expect(hasFindings({ ...clean, attention: 1 })).toBe(true);
  });

  it("names the copies in plain words", () => {
    expect(copyLine({ page: 2, copies: [3] })).toBe("Page 3 is a copy of page 2.");
    expect(copyLine({ page: 2, copies: [3, 4, 5] })).toBe(
      "Pages 3, 4 and 5 are copies of page 2.",
    );
  });
});
