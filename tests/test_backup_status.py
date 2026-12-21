"""What the admin's screen is told about backups and restore tests."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from medextract import backupstatus
from medextract.api import create_app
from test_api_and_llm import sign_in

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
RUN_HEAD = "when\tresult\tfile\tbytes\tsha256\tcopied_off\tremoved\tnote\n"
TEST_HEAD = "when\tby\tbackup\tsha256\tfound\tresult\n"


def _stamp(hours_ago: float) -> str:
    return (NOW - timedelta(hours=hours_ago)).strftime("%Y%m%dT%H%M%SZ")


def _run(hours_ago, result="ok", copied="yes", note="kept 30 days"):
    stamp = _stamp(hours_ago)
    if result != "ok":
        return f"{stamp}\tfailed\t-\t-\t-\t-\t-\t{note}\n"
    return f"{stamp}\tok\tmedextract-{stamp}.mxb\t2048\tabc123\t{copied}\t1\t{note}\n"


def _test(days_ago, result="passed", by="admin"):
    return f"{_stamp(days_ago * 24)}\t{by}\tmedextract-x.mxb\tabc123\t5 tables\t{result}\n"


@pytest.fixture
def records(tmp_path, monkeypatch):
    folder = tmp_path / "backup-records"
    folder.mkdir()
    monkeypatch.setenv(backupstatus.RECORDS_ENV, str(folder))

    def write(runs="", tests=""):
        (folder / "backup-record.tsv").write_text(RUN_HEAD + runs, encoding="utf-8")
        (folder / "restore-tests.tsv").write_text(TEST_HEAD + tests, encoding="utf-8")

    return write


def test_nothing_is_claimed_where_backups_are_not_reported(monkeypatch):
    monkeypatch.delenv(backupstatus.RECORDS_ENV, raising=False)
    assert backupstatus.status(NOW) == {"reported": False, "problems": []}


def test_a_healthy_schedule_has_no_problems(records):
    records(_run(50) + _run(26) + _run(2), _test(10))
    state = backupstatus.status(NOW)
    assert state["problems"] == []
    assert state["last_good"]["hours_ago"] == 2 and state["last_good"]["copied_off"] is True
    assert state["last_good"]["kept"] == "kept 30 days"
    assert state["last_test"] == {
        "when": "2026-12-08T12:00:00+00:00", "by": "admin", "days_ago": 10,
    }  # fmt: skip
    # Newest first, with sizes as numbers.
    assert [run["ok"] for run in state["runs"]] == [True, True, True]
    assert state["runs"][0]["bytes"] == 2048 and state["runs"][0]["removed"] == 1


def test_a_failed_run_is_the_first_problem_and_says_where_it_stopped(records):
    records(_run(26) + _run(2, "failed", note="stopped while copying the database"), _test(10))
    state = backupstatus.status(NOW)
    assert state["problems"] == ["The last backup run failed (stopped while copying the database)."]
    assert state["last_good"]["hours_ago"] == 26
    assert state["runs"][0]["ok"] is False


def test_a_backup_that_never_ran_is_caught_by_the_clock(records):
    # The script wrote nothing for three days, so there is no failure line.
    records(_run(72), _test(10))
    assert backupstatus.status(NOW)["problems"] == [
        "The newest good backup is 72 hours old. One is expected every day."
    ]
    records("", _test(10))
    assert backupstatus.status(NOW)["problems"] == ["No good backup has been recorded."]


def test_a_backup_left_on_the_servers_own_disk_is_a_problem(records):
    records(_run(2, copied="no"), _test(10))
    (problem,) = backupstatus.status(NOW)["problems"]
    assert "not copied to the second volume" in problem


def test_the_restore_test_is_due_every_quarter(records, monkeypatch):
    records(_run(2), "")
    assert backupstatus.status(NOW)["problems"] == [
        "No restore test has passed yet. One is due every quarter."
    ]
    records(_run(2), _test(100))
    (late,) = backupstatus.status(NOW)["problems"]
    assert "100 days ago" in late and "every 92 days" in late
    records(_run(2), _test(40) + _test(1, "FAILED while opening the backup"))
    state = backupstatus.status(NOW)
    assert state["problems"] == [
        "The last restore test did not pass (FAILED while opening the backup)."
    ]
    assert state["last_test"]["days_ago"] == 40 and state["tests"][0]["passed"] is False
    monkeypatch.setenv(backupstatus.TEST_DAYS_ENV, "30")
    records(_run(2), _test(40))
    assert "every 30 days" in backupstatus.status(NOW)["problems"][0]


def test_a_damaged_record_line_is_skipped_not_fatal(records):
    damaged = "garbage with no tabs\n" + "notadate\tok\tx\t1\ta\tyes\t0\tn\n"
    records(_run(26) + damaged + _run(2), "")
    state = backupstatus.status(NOW)
    assert len(state["runs"]) == 2 and state["last_good"]["hours_ago"] == 2


def test_only_the_admin_is_told(tmp_path, records):
    records(_run(2, "failed", note="stopped while locking the backup"), "")
    samples = tmp_path / "samples"
    samples.mkdir()
    (samples / "manifest.json").write_text('{"cases": []}', encoding="utf-8")
    app = create_app(
        root=tmp_path, outputs=tmp_path / "outputs", reviews=tmp_path / "review",
        samples=samples, inbox=tmp_path / "inbox",
    )  # fmt: skip
    admin = sign_in(TestClient(app), "admin")
    told = admin.get("/api/backups")
    assert told.status_code == 200
    assert told.json()["problems"][0].startswith("The last backup run failed")
    for role in ("nurse", "adjuster"):
        assert sign_in(TestClient(app), role).get("/api/backups").status_code == 403
    assert TestClient(app).get("/api/backups").status_code == 401
