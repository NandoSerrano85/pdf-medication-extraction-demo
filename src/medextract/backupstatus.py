"""What the admin is told about backups.

The backup scripts run on the host, outside the app. After every run, good
or failed, they copy their two record files into the app's data folder:
``backup-record.tsv`` (one line per backup run) and ``restore-tests.tsv``
(one line per restore test). This module reads them and says, in plain
sentences, whether anything needs a person: a failed run, no good backup for
too long, a backup that was not copied to the second volume, or a restore
test that is due.

The app cannot make or open a backup. It only reports. A backup that never
runs writes no record at all, which is why lateness is worked out here from
the clock and not left to the script.

Nothing in the record files comes from a patient's record: they hold times,
file names, sizes and checksums.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

RECORDS_ENV = "MEDEXTRACT_BACKUP_RECORDS"
LATE_HOURS_ENV = "MEDEXTRACT_BACKUP_LATE_HOURS"
TEST_DAYS_ENV = "MEDEXTRACT_RESTORE_TEST_DAYS"
RUNS_SHOWN = 10


def records_dir() -> Path | None:
    value = os.environ.get(RECORDS_ENV, "").strip()
    return Path(value) if value else None


def _number(name: str, default: int) -> int:
    try:
        return max(1, int(os.environ.get(name, "") or default))
    except ValueError:
        return default


def _rows(path: Path) -> list[dict[str, str]]:
    """The lines of one record file. A damaged line is skipped, not fatal."""

    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    if not lines:
        return []
    names = lines[0].split("\t")
    rows = []
    for line in lines[1:]:
        cells = line.split("\t")
        if len(cells) == len(names) and _when(cells[0]) is not None:
            rows.append(dict(zip(names, (cell[:300] for cell in cells), strict=True)))
    return rows


def _when(stamp: str) -> datetime | None:
    try:
        return datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
    except ValueError:
        return None


def _iso(stamp: str) -> str:
    moment = _when(stamp)
    return moment.isoformat() if moment else stamp


def status(now: datetime | None = None) -> dict[str, Any]:
    """The state of backups for the admin's screen."""

    folder = records_dir()
    if folder is None:
        return {"reported": False, "problems": []}
    now = now or datetime.now(UTC)
    late_hours = _number(LATE_HOURS_ENV, 36)
    test_days = _number(TEST_DAYS_ENV, 92)
    runs = _rows(folder / "backup-record.tsv")
    tests = _rows(folder / "restore-tests.tsv")
    problems: list[str] = []

    good = [run for run in runs if run.get("result") == "ok"]
    last_good = None
    if good:
        run = good[-1]
        hours = int((now - _when(run["when"])).total_seconds() // 3600)
        last_good = {
            "when": _iso(run["when"]),
            "hours_ago": max(0, hours),
            "file": run.get("file"),
            "copied_off": run.get("copied_off") == "yes",
            "kept": run.get("note"),
        }
        if hours > late_hours:
            problems.append(
                f"The newest good backup is {hours} hours old. One is expected every day."
            )
        if not last_good["copied_off"]:
            problems.append(
                "The newest backup was not copied to the second volume. "
                "It exists only on the server's own disk."
            )
    else:
        problems.append("No good backup has been recorded.")
    if runs and runs[-1].get("result") != "ok":
        why = runs[-1].get("note") or "no reason recorded"
        problems.insert(0, f"The last backup run failed ({why}).")

    passed = [test for test in tests if test.get("result") == "passed"]
    last_test = None
    if passed:
        test = passed[-1]
        days = (now - _when(test["when"])).days
        last_test = {"when": _iso(test["when"]), "by": test.get("by"), "days_ago": max(0, days)}
        if days > test_days:
            problems.append(
                f"The last restore test that passed was {days} days ago. "
                f"One is due every {test_days} days."
            )
    else:
        problems.append("No restore test has passed yet. One is due every quarter.")
    if tests and tests[-1].get("result") != "passed":
        problems.append(f"The last restore test did not pass ({tests[-1].get('result')}).")

    return {
        "reported": True,
        "problems": problems,
        "late_after_hours": late_hours,
        "test_every_days": test_days,
        "last_good": last_good,
        "last_test": last_test,
        "runs": [
            {
                "when": _iso(run["when"]),
                "ok": run.get("result") == "ok",
                "file": run.get("file"),
                "bytes": int(run["bytes"]) if run.get("bytes", "").isdigit() else None,
                "copied_off": run.get("copied_off") == "yes",
                "removed": int(run["removed"]) if run.get("removed", "").isdigit() else None,
                "note": run.get("note"),
            }
            for run in reversed(runs[-RUNS_SHOWN:])
        ],
        "tests": [
            {
                "when": _iso(test["when"]),
                "by": test.get("by"),
                "backup": test.get("backup"),
                "passed": test.get("result") == "passed",
                "result": test.get("result"),
            }
            for test in reversed(tests[-5:])
        ],
    }
