import { useState } from "react";
import type { Evidence, Finding, RuleFindings } from "../types";
import { Fold } from "./Fold";
import { tallMan } from "../lib/tallMan";

interface Props {
  findings: RuleFindings;
  onEvidence: (evidence: Evidence) => void;
  // False folds the section to its heading until it is opened.
  startOpen?: boolean;
}

// Flags first, highest severity first. Rules that were met come last.
const SEVERITY_ORDER: Record<string, number> = { high: 0, medium: 1, low: 2 };

export function sortFindings(findings: Finding[]): Finding[] {
  return findings.slice().sort((a, b) => {
    if (a.status !== b.status) return a.status === "flag" ? -1 : 1;
    return (SEVERITY_ORDER[a.severity] ?? 3) - (SEVERITY_ORDER[b.severity] ?? 3);
  });
}

export function Findings({ findings, onEvidence, startOpen }: Props) {
  const [showRules, setShowRules] = useState(false);
  const rows = sortFindings(findings.findings);
  return (
    <Fold
      id="section-rules"
      className="rules"
      startOpen={startOpen}
      head={
        <>
          <h3>Medication rules</h3>
          <span className={findings.flag_count ? "pill warn" : "pill ok"}>
            {findings.flag_count === 1 ? "1 flag" : `${findings.flag_count} flags`}
          </span>
        </>
      }
    >
      <p className="findings-note">
        {findings.rules.length === 1 ? "1 written rule" : `${findings.rules.length} written rules`}{" "}
        checked against{" "}
        {findings.medications_checked === 1
          ? "1 medication"
          : `${findings.medications_checked} medications`}
        . {findings.note}
      </p>
      {rows.length === 0 ? <p className="empty">No rule applies to this case.</p> : null}
      <ul>
        {rows.map((finding) => (
          <li key={finding.id} className={`finding ${finding.status}`}>
            <div className="finding-head">
              <span className={pillClass(finding)} tabIndex={0}
                data-tip={severityTip(finding)}
                aria-description={severityTip(finding)}
              >
                {finding.status === "met" ? "Met" : finding.severity}
              </span>
              <strong>{finding.rule_title}</strong>
              <span className="rule-id">{finding.rule_id}</span>
            </div>
            <p>{finding.message}</p>
            <div className="value-line">
              {finding.evidence.map((item, index) =>
                item.page ? (
                  <button
                    key={`${item.medication_name}-${index}`}
                    type="button"
                    className="page-chip"
                    onClick={() => onEvidence(item)}
                  >
                    {tallMan(item.medication_name)} · Page {item.page}
                  </button>
                ) : (
                  <span key={`${item.medication_name}-${index}`} className="pill">
                    {tallMan(item.medication_name)} · no page
                  </span>
                ),
              )}
            </div>
            {finding.unreviewed ? (
              <div className="reasons">Rests on a value that is still waiting for review.</div>
            ) : null}
          </li>
        ))}
      </ul>
      <button type="button" className="btn quiet" onClick={() => setShowRules((open) => !open)}>
        {showRules ? "Hide the written rules" : "Show the written rules"}
      </button>
      {showRules ? (
        <ol className="rule-book">
          {findings.rules.map((rule) => (
            <li key={rule.id}>
              <strong>
                {rule.id} · {rule.title}
              </strong>
              <span>{rule.text}</span>
            </li>
          ))}
        </ol>
      ) : null}
    </Fold>
  );
}

function pillClass(finding: Finding): string {
  if (finding.status === "met") return "pill ok";
  if (finding.severity === "high") return "pill bad";
  return "pill warn";
}

// What the word on a finding means, for someone new to the screen.
export function severityTip(finding: Finding): string {
  if (finding.status === "met") return "This rule was checked and nothing was found.";
  const rank =
    finding.severity === "high"
      ? "High: the most urgent. Look at it before you confirm anything."
      : finding.severity === "medium"
        ? "Medium: check it before the packet is finished."
        : "Low: the least urgent. Usually something missing or untidy, not a safety problem.";
  return `${rank} Each written rule carries its own level. A flag is evidence for a reviewer, not a decision.`;
}
