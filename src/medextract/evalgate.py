"""The eval gate: block a change that makes the reader worse.

A medical version of the owner's ``eval-gate`` harness. That one grades a
five-way email classifier. This one grades a medication list, where the two
ways to be wrong are not equal: a value left blank goes to a person, and a
wrong value that looks sure of itself can reach a patient.

Every labeled medication in the sample packets becomes a handful of yes/no
checks: was it found, is each field right, is the page right. Each packet adds
one more: were any medications reported that are not in the labels. A check is
``right``, ``missing`` (left blank, a person is asked) or ``wrong`` (a value
that differs from the label, a value where the label has none, or a
medication that is not there).

The gate runs the checks on this change and on the code it would replace,
over the same packets and labels, and blocks when:

1. the share of checks that are right is below a floor;
2. that share fell by more than the allowed drop;
3. it fell by less, and the paired exact McNemar test says it is not chance;
4. a safety field (dose, frequency, a made-up medication) is newly wrong.

Rule 4 is the medical one. It has no allowance, because fixing ten rows does
not pay for one new wrong dose.
"""

from __future__ import annotations

import json
import tomllib
from collections import Counter
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from medextract.evalscore import _align, _gold_row, _outcome, _pred_row
from medextract.gatestats import Proportion, mcnemar_exact, proportion
from medextract.models import FIELDS
from medextract.paths import config_dir, ground_truth_dir, output_dir
from medextract.pipeline import load_manifest

MARKER = "<!-- medextract-eval-gate -->"
PAGE = "source_page"
EXTRA = "extra_medication"
CHECK_KINDS: tuple[str, ...] = (*FIELDS, PAGE, EXTRA)
_LABELS = {
    "medication_name": "Medication found",
    "dose": "Dose",
    "frequency": "Frequency",
    "start_date": "Start date",
    "prescriber": "Prescriber",
    PAGE: "Page",
    EXTRA: "No made-up medications (per packet)",
}
_LISTED = 40


class GateError(ValueError):
    """Two runs cannot be compared, or there is nothing to grade."""


@dataclass(frozen=True, slots=True)
class Check:
    """One yes/no question about one packet, with what was expected and read."""

    id: str
    case_id: str
    set: str
    field: str
    state: str  # right, missing or wrong
    expected: str = ""
    actual: str = ""

    @property
    def passed(self) -> bool:
        return self.state == "right"


@dataclass(frozen=True, slots=True)
class GatePolicy:
    """The thresholds. They live in ``config/evalgate.toml`` so a change is reviewed."""

    min_pass_rate: float = 0.80
    max_drop: float = 0.02
    alpha: float = 0.05
    safety_fields: tuple[str, ...] = ("dose", "frequency", EXTRA)
    max_new_wrong: int = 0

    def __post_init__(self) -> None:
        if not 0.0 <= self.min_pass_rate <= 1.0:
            raise ValueError(f"min_pass_rate must be in [0, 1], got {self.min_pass_rate}")
        if not 0.0 <= self.max_drop <= 1.0:
            raise ValueError(f"max_drop must be in [0, 1], got {self.max_drop}")
        if not 0.0 < self.alpha < 1.0:
            raise ValueError(f"alpha must be in (0, 1), got {self.alpha}")
        if self.max_new_wrong < 0:
            raise ValueError(f"max_new_wrong must be 0 or more, got {self.max_new_wrong}")
        unknown = sorted(set(self.safety_fields) - set(CHECK_KINDS))
        if unknown:
            raise ValueError(f"safety_fields has unknown names: {unknown}")


@dataclass(frozen=True, slots=True)
class Comparison:
    """The two runs side by side, check by check."""

    n: int
    both_pass: int
    both_fail: int
    fixed: tuple[Check, ...]
    broken: tuple[Check, ...]
    new_wrong: tuple[Check, ...]
    p_value: float

    @property
    def delta(self) -> float:
        return (len(self.fixed) - len(self.broken)) / self.n if self.n else 0.0


@dataclass(frozen=True, slots=True)
class Decision:
    passed: bool
    candidate: Proportion
    baseline: Proportion | None
    comparison: Comparison | None
    reasons: tuple[str, ...]
    warnings: tuple[str, ...]


def default_policy_path() -> Path:
    return config_dir() / "evalgate.toml"


def load_policy(path: Path | None = None) -> GatePolicy:
    path = path or default_policy_path()
    if not path.is_file():
        raise FileNotFoundError(f"Missing gate policy {path}")
    table = tomllib.loads(path.read_text(encoding="utf-8")).get("gate", {})
    known = {"min_pass_rate", "max_drop", "alpha", "safety_fields", "max_new_wrong"}
    unknown = sorted(set(table) - known)
    if unknown:
        raise ValueError(f"{path.name} has unknown settings: {unknown}")
    if "safety_fields" in table:
        table["safety_fields"] = tuple(table["safety_fields"])
    return GatePolicy(**table)


def grade_case(truth: dict[str, Any], extraction: dict[str, Any], set_name: str) -> list[Check]:
    """Every check for one packet. The ids depend on the labels only."""

    case_id = truth["case_id"]
    gold = [_gold_row(row) for row in truth["medications"]]
    for raw, row in zip(truth["medications"], gold, strict=True):
        for field in FIELDS:
            # The labels are written in the reader's own standard wording. The
            # grader runs them through the same normalizer as the reader, so a
            # normalizer bug would bend both sides alike and hide itself.
            if raw.get(field) and row[field] != raw[field]:
                raise GateError(
                    f"label {raw[field]!r} ({field}, {case_id}) became {row[field]!r} when "
                    "normalized: the normalizer changed, or the label is not in standard wording"
                )
    pred = [_pred_row(row) for row in extraction["medications"]]
    alignment, unmatched = _align(gold, pred)
    found = {id(gold_row): pred_row for gold_row, pred_row in alignment}
    checks: list[Check] = []

    def add(row_id: str, field: str, state: str, expected: Any, actual: Any) -> None:
        checks.append(
            Check(
                id=f"{row_id}/{field}",
                case_id=case_id,
                set=set_name,
                field=field,
                state=state,
                expected="" if expected is None else str(expected),
                actual="" if actual is None else str(actual),
            )
        )

    for index, gold_row in enumerate(gold, start=1):
        name = gold_row["medication_name"] or ""
        row_id = f"{case_id}/{index}-{name.replace(' ', '-')}"
        pred_row = found.get(id(gold_row))
        if pred_row is None:
            add(row_id, "medication_name", "missing", name, None)
            for field in FIELDS[1:]:
                add(row_id, field, "missing" if gold_row[field] else "right", gold_row[field], None)
            add(row_id, PAGE, "missing", gold_row[PAGE], None)
            continue
        add(row_id, "medication_name", "right", name, pred_row["medication_name"])
        for field in FIELDS[1:]:
            outcome = _outcome(gold_row[field], pred_row[field])
            state = {"tp": "right", "ignore": "right", "fn": "missing"}.get(outcome, "wrong")
            add(row_id, field, state, gold_row[field], pred_row[field])
        page_ok = pred_row[PAGE] == gold_row[PAGE]
        add(row_id, PAGE, "right" if page_ok else "wrong", gold_row[PAGE], pred_row[PAGE])

    extras = sorted(row["medication_name"] or "(no name)" for row in unmatched)
    add(case_id, EXTRA, "wrong" if extras else "right", None, "; ".join(extras))
    return checks


def grade_outputs(
    output_root: Path | None = None, truth_root: Path | None = None
) -> list[Check]:
    """Grade every packet in the manifest from its saved extraction."""

    output_root = output_root or output_dir()
    truth_root = truth_root or ground_truth_dir()
    checks: list[Check] = []
    for case in load_manifest():
        case_id = case["case_id"]
        extraction_path = output_root / case_id / "extraction.json"
        truth_path = truth_root / f"{case_id}.json"
        if not extraction_path.is_file():
            raise FileNotFoundError(
                f"Missing extraction for {case_id} in {output_root}. "
                "Run python -m medextract extract --all"
            )
        if not truth_path.is_file():
            raise FileNotFoundError(f"Missing ground truth {truth_path}")
        checks.extend(
            grade_case(
                json.loads(truth_path.read_text(encoding="utf-8")),
                json.loads(extraction_path.read_text(encoding="utf-8")),
                case.get("set") or "core",
            )
        )
    return checks


def pass_rate(checks: Sequence[Check]) -> Proportion:
    return proportion(sum(check.passed for check in checks), len(checks))


def _extras(check: Check) -> Counter[str]:
    return Counter(part for part in check.actual.split("; ") if part)


def _newly_wrong(before: Check, after: Check) -> bool:
    if after.state != "wrong":
        return False
    if before.state != "wrong":
        return True
    # A packet that already had a made-up medication and now has another.
    return after.field == EXTRA and bool(_extras(after) - _extras(before))


def compare(baseline: Sequence[Check], candidate: Sequence[Check]) -> Comparison:
    """Pair two runs by check id. They must cover exactly the same checks."""

    base_by_id = {check.id: check for check in baseline}
    cand_by_id = {check.id: check for check in candidate}
    if len(base_by_id) != len(baseline) or len(cand_by_id) != len(candidate):
        raise GateError("a run contains the same check twice")
    if base_by_id.keys() != cand_by_id.keys():
        only_base = sorted(base_by_id.keys() - cand_by_id.keys())[:5]
        only_cand = sorted(cand_by_id.keys() - base_by_id.keys())[:5]
        raise GateError(
            "the two runs were graded on different labels; "
            f"only in baseline: {only_base}, only in candidate: {only_cand}"
        )
    fixed: list[Check] = []
    broken: list[Check] = []
    new_wrong: list[Check] = []
    both_pass = both_fail = 0
    for check_id in sorted(base_by_id):
        before, after = base_by_id[check_id], cand_by_id[check_id]
        if before.passed and after.passed:
            both_pass += 1
        elif not before.passed and not after.passed:
            both_fail += 1
        elif after.passed:
            fixed.append(after)
        else:
            broken.append(after)
        if _newly_wrong(before, after):
            new_wrong.append(after)
    return Comparison(
        n=len(base_by_id),
        both_pass=both_pass,
        both_fail=both_fail,
        fixed=tuple(fixed),
        broken=tuple(broken),
        new_wrong=tuple(new_wrong),
        p_value=mcnemar_exact(len(broken), len(fixed)),
    )


def format_p(p_value: float) -> str:
    return "p<0.001" if p_value < 0.001 else f"p={p_value:.3f}"


def decide(
    candidate: Sequence[Check], baseline: Sequence[Check] | None, policy: GatePolicy
) -> Decision:
    if not candidate:
        raise GateError("there are no checks to grade")
    cand = pass_rate(candidate)
    reasons: list[str] = []
    warnings: list[str] = []
    if cand.rate < policy.min_pass_rate:
        reasons.append(
            f"{cand.rate:.1%} of checks are right (n={cand.n}), below the floor "
            f"{policy.min_pass_rate:.1%}"
        )
    if baseline is None:
        warnings.append("no baseline run, so only the floor was checked")
        return Decision(not reasons, cand, None, None, tuple(reasons), tuple(warnings))
    base = pass_rate(baseline)
    comparison = compare(baseline, candidate)
    drop = -comparison.delta
    if drop > 0:
        described = (
            f"the share of checks that are right fell {drop * 100:.1f} points "
            f"({base.rate:.1%} to {cand.rate:.1%}, n={cand.n}; {len(comparison.broken)} broken, "
            f"{len(comparison.fixed)} fixed; exact McNemar {format_p(comparison.p_value)})"
        )
        if drop > policy.max_drop:
            reasons.append(f"{described}, more than the allowed {policy.max_drop * 100:.1f} points")
        elif comparison.p_value < policy.alpha:
            reasons.append(f"{described}, which is unlikely to be chance (alpha={policy.alpha})")
        else:
            warnings.append(f"{described}, within the allowed drop")
    unsafe = [check for check in comparison.new_wrong if check.field in policy.safety_fields]
    other = [check for check in comparison.new_wrong if check.field not in policy.safety_fields]
    if len(unsafe) > policy.max_new_wrong:
        reasons.append(
            f"{len(unsafe)} safety check(s) are newly wrong (allowed {policy.max_new_wrong}): "
            + ", ".join(_describe(check) for check in unsafe[:_LISTED])
        )
    elif unsafe:
        warnings.append(f"{len(unsafe)} safety check(s) are newly wrong, within the allowance")
    if other:
        warnings.append(
            f"{len(other)} other check(s) are newly wrong: "
            + ", ".join(_describe(check) for check in other[:_LISTED])
        )
    return Decision(not reasons, cand, base, comparison, tuple(reasons), tuple(warnings))


def _describe(check: Check) -> str:
    if check.field == EXTRA:
        return f"`{check.case_id}` reports `{check.actual}`, which is not in the labels"
    expected = check.expected or "nothing"
    return f"`{check.id}` expected `{expected}`, read `{check.actual or 'nothing'}`"


def _row(label: str, p: Proportion) -> str:
    return f"| {label} | {p.successes} | {p.n} | {p.rate:.1%} | {p.low:.1%} to {p.high:.1%} |"


def _breakdown(
    title: str,
    keys: Sequence[str],
    pick: str,
    candidate: Sequence[Check],
    baseline: Sequence[Check] | None,
    labels: dict[str, str] | None = None,
) -> list[str]:
    head = f"| {title} | Checks |"
    rule = "|---|---:|"
    if baseline is not None:
        head += " Right before |"
        rule += "---:|"
    head += " Right now | Left blank | Wrong |"
    rule += "---:|---:|---:|"
    lines = [head, rule]
    for key in keys:
        now = [check for check in candidate if getattr(check, pick) == key]
        if not now:
            continue
        line = f"| {(labels or {}).get(key, key)} | {len(now)} |"
        if baseline is not None:
            before = [check for check in baseline if getattr(check, pick) == key]
            line += f" {pass_rate(before).rate:.1%} |"
        missing = sum(check.state == "missing" for check in now)
        wrong = sum(check.state == "wrong" for check in now)
        line += f" {pass_rate(now).rate:.1%} | {missing} | {wrong} |"
        lines.append(line)
    return lines


def render_report(
    decision: Decision, candidate: Sequence[Check], baseline: Sequence[Check] | None = None
) -> str:
    """The pull request comment: the verdict first, then the numbers behind it."""

    lines = [MARKER, f"## Eval gate: {'PASSED' if decision.passed else 'BLOCKED'}", ""]
    lines += [f"- Blocked because {reason}." for reason in decision.reasons]
    lines += [f"- Note: {warning}." for warning in decision.warnings]
    if decision.reasons or decision.warnings:
        lines.append("")
    lines += [
        "Offline reader on our own synthetic packets. A check is one field of one labeled "
        "medication, or one packet's made-up medications. Intervals are 95% Wilson intervals.",
        "",
        "| Run | Right | Checks | Rate | 95% interval |",
        "|---|---:|---:|---:|---|",
    ]
    if decision.baseline is not None:
        lines.append(_row("Before (base branch)", decision.baseline))
    lines.append(_row("Now (this change)", decision.candidate))
    comparison = decision.comparison
    if comparison is not None:
        lines += [
            "",
            f"Same {comparison.n} checks in both runs: {len(comparison.broken)} broken, "
            f"{len(comparison.fixed)} fixed, {comparison.both_pass} right in both, "
            f"{comparison.both_fail} not right in both. Change: "
            f"{comparison.delta * 100:+.1f} points. Exact McNemar {format_p(comparison.p_value)}.",
        ]
    lines += ["", *_breakdown("Field", CHECK_KINDS, "field", candidate, baseline, _LABELS)]
    sets = sorted({check.set for check in candidate}, key=lambda name: (name != "core", name))
    lines += ["", *_breakdown("Packet set", sets, "set", candidate, baseline)]
    if comparison is not None:
        changes = (("Newly broken", comparison.broken), ("Newly fixed", comparison.fixed))
        for title, changed in changes:
            if not changed:
                continue
            lines += ["", f"{title} ({len(changed)}):", ""]
            lines += [f"- {_describe(check)}" for check in changed[:_LISTED]]
            if len(changed) > _LISTED:
                lines.append(f"- and {len(changed) - _LISTED} more")
    return "\n".join(lines) + "\n"


def write_checks(checks: Sequence[Check], path: Path) -> None:
    """One graded check per line, so a run can be read back later."""

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(asdict(check), sort_keys=True) + "\n" for check in checks),
        encoding="utf-8",
    )
