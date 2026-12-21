import type {
  CaseDetail,
  DrugHistory,
  Finding,
  HistoryCheck,
  Medication,
  OpioidCheck,
} from "../types";

// Where each warning about a packet is shown. A warning about one medication
// sits on that medication's card. A warning about two or more, or about the
// packet as a whole, sits once on a shared card above them. The checks keep
// the keys the server gave them, so a check answered on a card is the same
// check in the full sections further down.

// A written rule and an opioid check that say the same thing. The check is
// the one a person can answer, so it is the one shown.
const SAME_AS: Record<string, OpioidCheck["part"]> = {
  opioid_daily_total: "total",
  opioid_with_sedative: "sedative",
  opioid_duration: "duration",
};

export interface MedWarnings {
  // Rule flags that name only this medication. They are evidence to read.
  flags: Finding[];
  // An opioid order that could not be counted.
  checks: OpioidCheck[];
  // The drug's history, shown here: on the first card of that drug.
  drug: DrugHistory | null;
  // Another card of the same drug carries the history.
  historyOn: string | null;
  // How many checks on this card still wait for a person.
  open: number;
}

export interface SharedWarnings {
  checks: OpioidCheck[];
  flags: Finding[];
  open: number;
  settled: number;
}

export interface PlacedWarnings {
  byMedication: Map<string, MedWarnings>;
  shared: SharedWarnings;
  // History checks on a drug that has no medication card. They can only be
  // answered in the history section, so it must open by itself.
  historyElsewhere: number;
}

// The medications a rule flag is about, each once.
function cited(finding: Finding): string[] {
  return [...new Set(finding.evidence.map((item) => item.medication_id).filter((id): id is string => Boolean(id)))];
}

const isOpen = (check: { settled: boolean }) => !check.settled;

// A drug's history earns a place on a card when it changed or has a check.
// A drug started once and never touched says nothing the card does not.
export function historyMatters(drug: DrugHistory): boolean {
  return drug.needs_check || drug.changes > 0 || drug.checks.length > 0;
}

export function placeWarnings(
  detail: Pick<CaseDetail, "findings" | "opioids" | "history">,
  // In the order the cards are shown.
  medications: Pick<Medication, "id">[],
): PlacedWarnings {
  const onScreen = new Set(medications.map((item) => item.id));
  const byMedication = new Map<string, MedWarnings>();
  for (const medication of medications) {
    byMedication.set(medication.id, { flags: [], checks: [], drug: null, historyOn: null, open: 0 });
  }
  const shared: SharedWarnings = { checks: [], flags: [], open: 0, settled: 0 };

  const opioidChecks = detail.opioids.checks ?? [];
  for (const check of opioidChecks) {
    const own = check.part === "uncounted" && check.medication_id ? byMedication.get(check.medication_id) : undefined;
    if (own) {
      own.checks.push(check);
      if (isOpen(check)) own.open += 1;
    } else {
      shared.checks.push(check);
      if (isOpen(check)) shared.open += 1;
      else shared.settled += 1;
    }
  }

  const types = new Map(detail.findings.rules.map((rule) => [rule.id, rule.type]));
  const parts = new Set(opioidChecks.map((check) => check.part));
  for (const finding of detail.findings.findings) {
    if (finding.status !== "flag") continue;
    const twin = SAME_AS[types.get(finding.rule_id) || ""];
    if (twin && parts.has(twin)) continue;
    const about = cited(finding).filter((id) => onScreen.has(id));
    if (about.length === 1) byMedication.get(about[0])!.flags.push(finding);
    else shared.flags.push(finding);
  }

  let historyElsewhere = 0;
  for (const drug of detail.history.drugs) {
    const cards = medications.filter((item) => drug.medication_ids.includes(item.id));
    if (cards.length === 0) {
      historyElsewhere += drug.checks.filter(isOpen).length;
      continue;
    }
    if (!historyMatters(drug)) continue;
    const first = byMedication.get(cards[0].id)!;
    first.drug = drug;
    first.open += drug.checks.filter(isOpen).length;
    for (const other of cards.slice(1)) byMedication.get(other.id)!.historyOn = drug.name;
  }

  return { byMedication, shared, historyElsewhere };
}

// The check behind a line of wording on a drug, or on one page of it.
export function drugCheck(drug: DrugHistory, text: string, page: number | null): HistoryCheck | undefined {
  return drug.checks.find((check) => check.text === text && check.page === page);
}

// "2 warnings to check", "1 warning to check, 1 checked", "All 2 checked".
export function warningCount(open: number, settled: number): string {
  const word = (count: number) => (count === 1 ? "warning" : "warnings");
  if (open > 0) return `${open} ${word(open)} to check${settled ? `, ${settled} checked` : ""}`;
  return settled ? `All ${settled} checked` : "";
}
