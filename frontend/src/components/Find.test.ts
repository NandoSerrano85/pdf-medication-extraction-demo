import { describe, expect, it } from "vitest";
import { foundLine } from "./Find";

describe("how many packets the list shows", () => {
  it("gives the whole count when nothing narrows the list", () => {
    expect(foundLine(2268, 2268, false)).toBe("2,268 packets");
    expect(foundLine(1, 1, false)).toBe("1 packet");
  });

  it("says how many of the whole match a search or a filter", () => {
    expect(foundLine(12, 2268, true)).toBe("12 of 2,268 packets");
    expect(foundLine(0, 16, true)).toBe("0 of 16 packets");
  });
});
