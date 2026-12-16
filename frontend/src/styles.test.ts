import { describe, expect, it } from "vitest";
import css from "./styles.css?raw";

// The rules in docs/DESIGN_GUIDELINES.md that can be checked by reading the
// stylesheet. They fail here, in the test run, instead of in a review.
describe("stylesheet", () => {
  it("has no text smaller than 14px", () => {
    const sizes = [...css.matchAll(/font-size:\s*([\d.]+)(rem|px)/g)].map((match) =>
      match[2] === "rem" ? Number(match[1]) * 16 : Number(match[1]),
    );
    expect(sizes.length).toBeGreaterThan(20);
    expect(Math.min(...sizes)).toBeGreaterThanOrEqual(14);
  });

  it("never changes the case of text, so drug names show exactly as written", () => {
    expect(css).not.toMatch(/text-transform/);
  });

  it("cuts no text off with an ellipsis", () => {
    expect(css).not.toMatch(/text-overflow/);
  });

  it("uses digits of equal width", () => {
    expect(css).toMatch(/font-variant-numeric:\s*tabular-nums/);
  });
});
