import { describe, expect, it } from "vitest";
import type { Finding } from "../types";
import { sortFindings } from "./Findings";

function finding(id: string, status: "flag" | "met", severity: "high" | "medium" | "low"): Finding {
  return {
    id,
    rule_id: id,
    rule_title: id,
    severity,
    status,
    message: "",
    evidence: [],
    unreviewed: false,
  };
}

describe("sortFindings", () => {
  it("puts flags before met rules and high severity first", () => {
    const sorted = sortFindings([
      finding("met", "met", "high"),
      finding("low", "flag", "low"),
      finding("high", "flag", "high"),
      finding("medium", "flag", "medium"),
    ]);
    expect(sorted.map((item) => item.id)).toEqual(["high", "medium", "low", "met"]);
  });
});
