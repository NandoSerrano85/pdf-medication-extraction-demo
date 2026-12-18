from __future__ import annotations

import json
import shutil
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from medextract import evalgate
from medextract.cli import main
from medextract.evalgate import (
    EXTRA,
    Check,
    GateError,
    GatePolicy,
    compare,
    decide,
    grade_case,
    grade_outputs,
    load_policy,
    render_report,
)
from medextract.gatestats import mcnemar_exact, wilson_interval
from medextract.paths import repo_root


def _cell(value, page=1):
    return {"raw": value, "normalized": value, "page": page if value else None}


def _pred(name, dose, frequency, start=None, prescriber=None, page=1):
    return {
        "medication_name": _cell(name, page),
        "dose": _cell(dose, page),
        "frequency": _cell(frequency, page),
        "start_date": _cell(start, page),
        "prescriber": _cell(prescriber, page),
        "source_page": page,
    }


def _gold(name, dose, frequency, start=None, prescriber=None, page=1):
    return {
        "medication_name": name,
        "dose": dose,
        "frequency": frequency,
        "start_date": start,
        "prescriber": prescriber,
        "source_page": page,
        "source_kind": "typed",
    }


TRUTH = {
    "case_id": "mini",
    "medications": [
        _gold("lisinopril", "10 mg", "once daily", "2024-01-15", "Dr. Elena Cho", 2),
        _gold("aspirin", "81 mg", "once daily"),
    ],
}


def _grade(*rows):
    return grade_case(TRUTH, {"medications": list(rows)}, "core")


def _perfect():
    return _grade(
        _pred("lisinopril", "10 mg", "once daily", "2024-01-15", "Dr. Elena Cho", 2),
        _pred("aspirin", "81 mg", "once daily"),
    )


def _states(checks):
    return {check.id: check.state for check in checks}


def test_a_perfect_read_passes_every_check():
    checks = _perfect()
    assert len(checks) == 2 * 6 + 1
    assert all(check.passed for check in checks)


def test_blank_is_missing_and_a_different_value_is_wrong():
    states = _states(
        _grade(
            _pred("lisinopril", "20 mg", None, "2024-01-15", "Dr. Elena Cho", 3),
            _pred("aspirin", "81 mg", "once daily", prescriber="Dr. Omar Reyes"),
        )
    )
    assert states["mini/1-lisinopril/dose"] == "wrong"
    assert states["mini/1-lisinopril/frequency"] == "missing"
    assert states["mini/1-lisinopril/source_page"] == "wrong"
    # A value where the label has none is made up, not a bonus.
    assert states["mini/2-aspirin/prescriber"] == "wrong"
    assert states["mini/2-aspirin/start_date"] == "right"


def test_a_missed_medication_is_missing_and_a_made_up_one_is_wrong():
    checks = _grade(
        _pred("lisinopril", "10 mg", "once daily", "2024-01-15", "Dr. Elena Cho", 2),
        _pred("warfarin", "5 mg", "once daily"),
    )
    states = _states(checks)
    assert states["mini/2-aspirin/medication_name"] == "missing"
    assert states["mini/2-aspirin/dose"] == "missing"
    assert states["mini/2-aspirin/start_date"] == "right"
    extra = next(check for check in checks if check.field == EXTRA)
    assert (extra.state, extra.actual) == ("wrong", "warfarin")


def test_check_ids_depend_on_the_labels_only():
    assert [check.id for check in _perfect()] == [check.id for check in _grade()]


def test_a_label_the_normalizer_changes_is_an_error():
    truth = {"case_id": "mini", "medications": [_gold("aspirin", "81 mg", "BID")]}
    with pytest.raises(GateError, match="normalized"):
        grade_case(truth, {"medications": []}, "core")


def test_same_run_passes_and_reports_no_change():
    checks = _perfect()
    decision = decide(checks, checks, GatePolicy())
    assert decision.passed
    assert decision.comparison is not None
    assert not decision.comparison.broken
    assert not decision.reasons


def test_one_new_wrong_dose_blocks_even_when_more_is_fixed():
    before = _grade(_pred("lisinopril", "10 mg", None, None, None, 2))
    after = _grade(
        _pred("lisinopril", "20 mg", "once daily", "2024-01-15", "Dr. Elena Cho", 2),
        _pred("aspirin", "81 mg", "once daily"),
    )
    decision = decide(after, before, GatePolicy(min_pass_rate=0.0))
    assert decision.comparison.delta > 0
    assert not decision.passed
    assert "newly wrong" in decision.reasons[0]
    assert "20 mg" in decision.reasons[0]


def test_a_dose_newly_left_blank_is_not_a_safety_block():
    before = _perfect()
    after = _grade(
        _pred("lisinopril", None, "once daily", "2024-01-15", "Dr. Elena Cho", 2),
        _pred("aspirin", "81 mg", "once daily"),
    )
    decision = decide(after, before, GatePolicy(min_pass_rate=0.0, max_drop=0.5, alpha=0.001))
    assert decision.passed
    assert "within the allowed drop" in decision.warnings[0]


def test_a_second_made_up_medication_in_the_same_packet_blocks():
    lisinopril = _pred("lisinopril", "10 mg", "once daily", "2024-01-15", "Dr. Elena Cho", 2)
    aspirin = _pred("aspirin", "81 mg", "once daily")
    before = _grade(lisinopril, aspirin, _pred("warfarin", "5 mg", "once daily"))
    same = decide(before, before, GatePolicy(min_pass_rate=0.0))
    assert same.passed
    after = _grade(
        lisinopril, aspirin, _pred("warfarin", "5 mg", "once daily"), _pred("digoxin", None, None)
    )
    decision = decide(after, before, GatePolicy(min_pass_rate=0.0))
    assert not decision.passed
    assert "digoxin" in decision.reasons[0]


def test_a_newly_wrong_prescriber_warns_but_does_not_block_on_its_own():
    before = _perfect()
    after = _grade(
        _pred("lisinopril", "10 mg", "once daily", "2024-01-15", "Dr. Omar Reyes", 2),
        _pred("aspirin", "81 mg", "once daily"),
    )
    decision = decide(after, before, GatePolicy(min_pass_rate=0.0, max_drop=0.5, alpha=0.001))
    assert decision.passed
    assert any("other check(s) are newly wrong" in warning for warning in decision.warnings)


def test_a_drop_past_the_allowance_blocks_and_the_floor_blocks():
    before = _perfect()
    after = _grade(_pred("lisinopril", "10 mg", "once daily", "2024-01-15", "Dr. Elena Cho", 2))
    decision = decide(after, before, GatePolicy(min_pass_rate=0.9, max_drop=0.02))
    assert not decision.passed
    assert any("below the floor" in reason for reason in decision.reasons)
    assert any("more than the allowed" in reason for reason in decision.reasons)


def test_a_change_that_only_fixes_is_never_blocked_for_regression():
    before = _grade()
    decision = decide(_perfect(), before, GatePolicy(min_pass_rate=0.0))
    assert decision.passed
    assert len(decision.comparison.fixed) == 10
    assert not decision.comparison.broken


def test_no_baseline_checks_the_floor_only():
    decision = decide(_perfect(), None, GatePolicy())
    assert decision.passed
    assert "no baseline" in decision.warnings[0]


def test_runs_on_different_labels_cannot_be_compared():
    checks = _perfect()
    with pytest.raises(GateError, match="different labels"):
        compare(checks[:-1], checks)
    with pytest.raises(GateError, match="twice"):
        compare([*checks, checks[0]], [*checks, checks[0]])
    with pytest.raises(GateError, match="no checks"):
        decide([], None, GatePolicy())


def test_policy_rejects_bad_values_and_unknown_settings(tmp_path):
    with pytest.raises(ValueError, match="max_drop"):
        GatePolicy(max_drop=2)
    with pytest.raises(ValueError, match="unknown names"):
        GatePolicy(safety_fields=("dosage",))
    path = tmp_path / "evalgate.toml"
    path.write_text("[gate]\nmin_pass = 0.5\n", encoding="utf-8")
    with pytest.raises(ValueError, match="unknown settings"):
        load_policy(path)


def test_committed_policy_loads_and_keeps_the_safety_rule():
    policy = load_policy()
    assert policy.max_new_wrong == 0
    assert {"dose", "frequency", EXTRA} <= set(policy.safety_fields)


def test_statistics_match_known_values():
    # Six checks broken and none fixed is the first count the exact test calls unlikely.
    assert mcnemar_exact(6, 0) == pytest.approx(0.03125)
    assert mcnemar_exact(5, 0) == pytest.approx(0.0625)
    assert mcnemar_exact(0, 0) == 1.0
    low, high = wilson_interval(60, 60)
    assert high == 1.0
    assert 0.93 < low < 0.95
    z2 = 1.959963984540054**2
    assert wilson_interval(0, 10)[1] == pytest.approx(z2 / (10 + z2), abs=1e-12)


def test_report_leads_with_the_verdict_and_names_what_broke():
    before = _perfect()
    after = [
        replace(check, state="wrong", actual="20 mg") if check.id.endswith("lisinopril/dose")
        else check
        for check in before
    ]
    report = render_report(decide(after, before, GatePolicy()), after, before)
    lines = report.splitlines()
    assert lines[0] == evalgate.MARKER
    assert lines[1] == "## Eval gate: BLOCKED"
    assert "Newly broken (1):" in report
    assert "expected `10 mg`, read `20 mg`" in report
    assert "| Dose | 2 | 100.0% | 50.0% | 0 | 1 |" in report


def test_sample_packets_pass_the_gate_against_themselves(sample_extractions, tmp_path, capsys):
    _, destination = sample_extractions
    checks = grade_outputs(destination)
    assert len({check.id for check in checks}) == len(checks)
    assert {check.set for check in checks} >= {"core", "messy", "holdout"}
    report = tmp_path / "report.md"
    rows = tmp_path / "checks.jsonl"
    code = main(
        [
            "gate",
            "--candidate", str(destination),
            "--baseline", str(destination),
            "--report", str(report),
            "--checks", str(rows),
        ]
    )
    assert code == 0
    assert "## Eval gate: PASSED" in report.read_text(encoding="utf-8")
    assert "0 broken, 0 fixed" in capsys.readouterr().out
    saved = [Check(**json.loads(line)) for line in rows.read_text().splitlines()]
    assert saved == checks


def test_gate_command_blocks_a_wrong_dose_and_reports_errors(sample_extractions, tmp_path, capsys):
    _, destination = sample_extractions
    broken = tmp_path / "broken"
    shutil.copytree(destination, broken)
    path = broken / "case-hale-htn" / "extraction.json"
    extraction = json.loads(path.read_text(encoding="utf-8"))
    row = next(r for r in extraction["medications"] if r["dose"]["normalized"] == "5 mg")
    row["dose"]["normalized"] = "50 mg"
    path.write_text(json.dumps(extraction), encoding="utf-8")
    code = main(["gate", "--candidate", str(broken), "--baseline", str(destination)])
    assert code == 1
    out = capsys.readouterr().out
    assert "## Eval gate: BLOCKED" in out
    assert "expected `5 mg`, read `50 mg`" in out
    assert main(["gate", "--candidate", str(tmp_path / "nowhere")]) == 2
    assert "error:" in capsys.readouterr().err


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        cwd=repo, check=True, capture_output=True,
    )


@pytest.fixture(scope="module")
def scratch_repo(tmp_path_factory):
    """A small git repository holding the reader, its config and the sample packets."""

    repo = tmp_path_factory.mktemp("scratch")
    root = repo_root()
    for name in ("src", "config", "schema", "scripts"):
        shutil.copytree(
            root / name, repo / name, ignore=shutil.ignore_patterns("__pycache__", "*.egg-info")
        )
    for name in ("samples", "ground_truth", "fixtures"):
        if (root / "data" / name).is_dir():
            shutil.copytree(root / "data" / name, repo / "data" / name)
    _git(repo, "init", "--quiet")
    _git(repo, "add", "-A")
    _git(repo, "commit", "--quiet", "-m", "base")
    return repo


def _run_gate(repo: Path, out: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", "scripts/ci_gate.sh", "HEAD"],
        cwd=repo, capture_output=True, text=True,
        env={
            "PATH": __import__("os").environ["PATH"],
            "HOME": str(out),
            "PYTHON": sys.executable,
            "EVALGATE_OUT": str(out),
        },
    )


def test_ci_script_blocks_a_broken_reader_even_with_a_loosened_policy(scratch_repo, tmp_path):
    """The same script the workflow runs, on a simulated pull request."""

    fields = scratch_repo / "src" / "medextract" / "fields.py"
    policy = scratch_repo / "config" / "evalgate.toml"
    saved = fields.read_text(encoding="utf-8"), policy.read_text(encoding="utf-8")
    marker = "    normalized = normalize_field(field, text)\n"
    assert marker in saved[0]
    try:
        clean = _run_gate(scratch_repo, tmp_path / "clean")
        assert clean.returncode == 0, clean.stderr
        assert "0 broken, 0 fixed" in clean.stdout

        # Every "twice daily" now reads as "once daily", and the same change
        # tries to switch the safety rule off.
        fields.write_text(
            saved[0].replace(
                marker,
                marker
                + '    if field == "frequency" and normalized:\n'
                + '        normalized = normalized.replace("twice", "once")\n',
            ),
            encoding="utf-8",
        )
        policy.write_text(
            "[gate]\nmin_pass_rate = 0.0\nmax_drop = 1.0\nsafety_fields = []\n"
            "max_new_wrong = 99\n",
            encoding="utf-8",
        )
        blocked = _run_gate(scratch_repo, tmp_path / "blocked")
        assert blocked.returncode == 1, blocked.stderr
        report = (tmp_path / "blocked" / "report.md").read_text(encoding="utf-8")
        assert "## Eval gate: BLOCKED" in report
        assert "safety check(s) are newly wrong" in report
        assert "expected `twice daily`, read `once daily`" in report
    finally:
        fields.write_text(saved[0], encoding="utf-8")
        policy.write_text(saved[1], encoding="utf-8")
