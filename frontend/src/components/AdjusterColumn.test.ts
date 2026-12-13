import { describe, expect, it } from "vitest";
import type { CaseDetail } from "../types";
import { evidenceCounts } from "./AdjusterColumn";

function med(review: boolean, nameStatus = "pending") {
  return { review_required: review, medication_name: { human_status: nameStatus } };
}

describe("evidenceCounts", () => {
  it("counts open reviews and leaves rejected medications out of the total", () => {
    const detail = {
      extraction: { medications: [med(true), med(false), med(false, "rejected")] },
      findings: {
        flag_count: 2,
        findings: [
          { status: "flag", unreviewed: true },
          { status: "flag", unreviewed: false },
          { status: "met", unreviewed: true },
        ],
      },
    } as unknown as CaseDetail;
    expect(evidenceCounts(detail)).toEqual({
      medications: 2,
      waiting: 1,
      flags: 2,
      unreviewedFlags: 1,
    });
  });
});
