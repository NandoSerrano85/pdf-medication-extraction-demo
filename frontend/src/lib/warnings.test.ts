import { describe, expect, it } from "vitest";
import type { DrugHistory, Finding, MedicationHistory, OpioidCheck, OpioidView, RuleFindings } from "../types";
import { historyMatters, placeWarnings, warningCount } from "./warnings";

function check(part: OpioidCheck["part"], medication_id: string | null, settled = false): OpioidCheck {
  return {
    part,
    medication_id,
    key: `${part}-${medication_id}`,
    text: part,
    page: 1,
    settled,
    settled_by: settled ? "nurse" : null,
    settled_at: null,
  };
}

function flag(id: string, rule_id: string, medications: (string | null)[]): Finding {
  return {
    id,
    rule_id,
    rule_title: rule_id,
    severity: "medium",
    status: "flag",
    message: "",
    evidence: medications.map((medication_id) => ({
      medication_id,
      medication_name: medication_id || "",
      page: 1,
      source_text: "",
    })),
    unreviewed: false,
  };
}

function drug(name: string, ids: string[], over: Partial<DrugHistory> = {}): DrugHistory {
  return {
    name,
    status: "active",
    current: null,
    changes: 0,
    needs_check: false,
    conflicts: [],
    medication_ids: ids,
    events: [],
    checks: [],
    ...over,
  };
}

const open = { key: "k", text: "t", page: null, settled: false, settled_by: null, settled_at: null };

function detail(findings: Finding[], checks: OpioidCheck[], drugs: DrugHistory[]) {
  return {
    findings: {
      rules: [
        { id: "MED-001", type: "max_daily_dose", title: "", text: "", severity: "high" },
        { id: "MED-003", type: "interaction", title: "", text: "", severity: "high" },
        { id: "MED-007", type: "opioid_with_sedative", title: "", text: "", severity: "high" },
      ],
      findings,
    } as unknown as RuleFindings,
    opioids: { checks } as unknown as OpioidView,
    history: { drugs } as unknown as MedicationHistory,
  };
}

const cards = [{ id: "oxy" }, { id: "lor" }, { id: "gaba-1" }, { id: "gaba-2" }];

describe("where each warning is shown", () => {
  it("puts a warning about one medication on its card and the rest on the shared card", () => {
    const placed = placeWarnings(
      detail(
        [flag("a", "MED-001", ["oxy"]), flag("b", "MED-003", ["oxy", "lor"])],
        [check("uncounted", "oxy"), check("sedative", "lor"), check("duration", null, true)],
        [],
      ),
      cards,
    );
    expect(placed.byMedication.get("oxy")!.flags.map((item) => item.id)).toEqual(["a"]);
    expect(placed.byMedication.get("oxy")!.checks.map((item) => item.part)).toEqual(["uncounted"]);
    expect(placed.byMedication.get("oxy")!.open).toBe(1);
    // A sedative with an opioid is about two medications, so it is shared.
    expect(placed.shared.checks.map((item) => item.part)).toEqual(["sedative", "duration"]);
    expect(placed.shared.flags.map((item) => item.id)).toEqual(["b"]);
    expect([placed.shared.open, placed.shared.settled]).toEqual([1, 1]);
  });

  it("shows a rule and the opioid check that says the same thing once", () => {
    const twin = flag("c", "MED-007", ["oxy", "lor"]);
    const both = placeWarnings(detail([twin], [check("sedative", "lor")], []), cards);
    expect(both.shared.flags).toEqual([]);
    expect(both.shared.checks).toHaveLength(1);
    // Without the check, the rule flag is the only place it is said.
    const alone = placeWarnings(detail([twin], [], []), cards);
    expect(alone.shared.flags.map((item) => item.id)).toEqual(["c"]);
  });

  it("gives a drug with two orders one history, on its first card", () => {
    const placed = placeWarnings(
      detail(
        [],
        [],
        [
          drug("gabapentin", ["gaba-2", "gaba-1"], { needs_check: true, checks: [open, { ...open, settled: true }] }),
          drug("oxycodone", ["oxy"]),
          drug("warfarin", [], { checks: [open] }),
        ],
      ),
      cards,
    );
    expect(placed.byMedication.get("gaba-1")!.drug?.name).toBe("gabapentin");
    expect(placed.byMedication.get("gaba-1")!.open).toBe(1);
    expect(placed.byMedication.get("gaba-2")!.drug).toBeNull();
    expect(placed.byMedication.get("gaba-2")!.historyOn).toBe("gabapentin");
    // Started once and never touched: nothing to add to the card.
    expect(placed.byMedication.get("oxy")!.drug).toBeNull();
    // A drug with no card keeps its check in the history section.
    expect(placed.historyElsewhere).toBe(1);
  });

  it("counts in plain words", () => {
    expect(historyMatters(drug("a", [], { changes: 1 }))).toBe(true);
    expect(warningCount(2, 0)).toBe("2 warnings to check");
    expect(warningCount(1, 1)).toBe("1 warning to check, 1 checked");
    expect(warningCount(0, 2)).toBe("All 2 checked");
    expect(warningCount(0, 0)).toBe("");
  });
});
