import { describe, expect, it } from "vitest";
import { TALL_MAN, tallMan } from "./tallMan";

describe("tallMan", () => {
  it("holds the 43 FDA names, 106 ISMP generic names and 22 ISMP brand names", () => {
    expect(TALL_MAN.size).toBe(171);
  });

  it("only changes the case of a name, never its letters", () => {
    for (const [key, shown] of TALL_MAN) expect(shown.toLowerCase()).toBe(key);
  });

  it("rewrites a listed name however it was typed", () => {
    expect(tallMan("hydroxyzine")).toBe("hydrOXYzine");
    expect(tallMan("Hydralazine")).toBe("hydrALAZINE");
    expect(tallMan("PREDNISONE")).toBe("predniSONE");
    expect(tallMan("metformin")).toBe("metFORMIN");
  });

  it("leaves names that are not on the lists as they are", () => {
    expect(tallMan("levothyroxine")).toBe("levothyroxine");
    expect(tallMan("morphine")).toBe("morphine");
  });

  it("finds a listed name inside a sentence or a combination", () => {
    expect(tallMan("tramadol and trazodone are both listed.")).toBe(
      "traMADol and traZODone are both listed.",
    );
    expect(tallMan("lisinopril-hydrochlorothiazide")).toBe("lisinopril-hydroCHLOROthiazide");
    expect(tallMan("solu-medrol")).toBe("SOLU-Medrol");
  });

  it("does not match part of a longer word", () => {
    expect(tallMan("quinines")).toBe("quinines");
    expect(tallMan("nonprednisone")).toBe("nonprednisone");
    expect(tallMan("prednisoneé")).toBe("prednisoneé");
  });

  it("keeps salt forms, release forms and strengths as written", () => {
    expect(tallMan("metoprolol succinate 25 mg")).toBe("metoprolol succinate 25 mg");
    expect(tallMan("hydroxyzine pamoate 25 mg")).toBe("hydrOXYzine pamoate 25 mg");
    expect(tallMan("hydroxyzine HCl 25 mg")).toBe("hydrOXYzine HCl 25 mg");
    expect(tallMan("metformin ER 1,000 mg")).toBe("metFORMIN ER 1,000 mg");
    expect(tallMan("morphine sulfate 15 mg")).toBe("morphine sulfate 15 mg");
  });

  it("still finds a name with a strength or punctuation typed against it", () => {
    expect(tallMan("prednisone5mg")).toBe("predniSONE5mg");
    expect(tallMan("(tramadol), trazodone.")).toBe("(traMADol), traZODone.");
  });

  it("handles each half of a combination, and a hyphenated brand before its halves", () => {
    expect(tallMan("glipizide-metformin 5-500 mg")).toBe("glipiZIDE-metFORMIN 5-500 mg");
    expect(tallMan("hydrocodone/acetaminophen")).toBe("HYDROcodone/acetaminophen");
    expect(tallMan("depo-medrol 40 mg")).toBe("DEPO-Medrol 40 mg");
    expect(tallMan("solu-cortef")).toBe("Solu-CORTEF");
  });

  it("has no name with a space in it, so no longer match can be missed", () => {
    for (const shown of TALL_MAN.values()) expect(shown).toMatch(/^[A-Za-z]+(-[A-Za-z]+)?$/);
  });
});
