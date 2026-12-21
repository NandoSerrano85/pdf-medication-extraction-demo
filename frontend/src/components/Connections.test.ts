import { describe, expect, it } from "vitest";
import { sendSummary } from "./Connections";

describe("what is ready to send, on the strip", () => {
  it("says it once when both recipients wait on the same medications", () => {
    const progress = { ready: 2, held: 4, complete: false };
    expect(sendSummary(progress, progress)).toEqual(["2 of 6 medications ready · 4 held for review"]);
  });

  it("names each recipient when they differ", () => {
    expect(
      sendSummary({ ready: 2, held: 4, complete: false }, { ready: 5, held: 1, complete: false }),
    ).toEqual([
      "Insurance: 2 of 6 medications ready · 4 held for review",
      "Pharmacy: 5 of 6 medications ready · 1 held for review",
    ]);
  });
});
