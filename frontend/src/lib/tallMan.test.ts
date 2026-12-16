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
  });
});
