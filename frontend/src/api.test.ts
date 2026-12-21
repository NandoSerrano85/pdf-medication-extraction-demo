import { describe, expect, it } from "vitest";
import { DROPPED, plainFailure } from "./api";

describe("failure messages", () => {
  it("never shows a browser or server phrase", () => {
    const shown = [DROPPED, ...[400, 403, 404, 413, 422, 429, 500, 502, 503].map(plainFailure)];
    for (const text of shown) {
      expect(text).not.toMatch(/fetch|server error|unprocessable|bad request|object/i);
      expect(text.endsWith(".")).toBe(true);
    }
  });
});
