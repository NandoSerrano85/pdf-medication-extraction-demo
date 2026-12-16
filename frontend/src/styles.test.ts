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

  // NIST GCR 15-996 recommends at least 6:1 between text and its background.
  it("puts white button text on a color with at least 6:1 contrast", () => {
    const luminance = (hex: string) => {
      const [r, g, b] = [1, 3, 5].map((at) => {
        const part = parseInt(hex.slice(at, at + 2), 16) / 255;
        return part <= 0.03928 ? part / 12.92 : ((part + 0.055) / 1.055) ** 2.4;
      });
      return 0.2126 * r + 0.7152 * g + 0.0722 * b;
    };
    for (const token of ["--action", "--action-hover", "--rose"]) {
      const hex = new RegExp(`${token}:\\s*(#[0-9a-f]{6})`).exec(css)?.[1];
      expect(hex, token).toBeDefined();
      expect(1.05 / (luminance(hex as string) + 0.05), token).toBeGreaterThanOrEqual(6);
    }
    // No rule may put white text straight onto the lighter rosewood.
    expect(css).not.toMatch(/background:\s*var\(--accent\);[^}]*color:\s*white/);
    expect(css).not.toMatch(/color:\s*white;[^}]*background:\s*var\(--accent\)/);
  });

  it("uses digits of equal width", () => {
    expect(css).toMatch(/font-variant-numeric:\s*tabular-nums/);
  });
});
