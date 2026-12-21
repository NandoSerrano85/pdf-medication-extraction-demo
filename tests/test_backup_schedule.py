"""Scheduled backups: the daily timer, the retention period, and the run record.

The scripts are run for real. Docker is replaced by a small stand-in on the
PATH, so the backup script's own logic is tested without a running stack.
scripts/stack_smoke.sh runs the same scripts against the built stack.
"""

import os
import stat
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from medextract.paths import repo_root

ROOT = repo_root()
SCRIPTS = ROOT / "scripts"

FAKE_DOCKER = """#!/usr/bin/env bash
# Stands in for `docker compose exec ...` in scripts/backup.sh.
args="$*"
case "$args" in
  *pg_dump*) [[ "${FAKE_FAIL:-}" == "db" ]] && exit 1; printf 'PGDMP-fake' ;;
  *"tar -C /data"*) tar -cf - -T /dev/null ;;
  *export-locked*) exit 1 ;;
  *backup-seal*) cat ;;
  *backup-records*)
    name="$(grep -o '[a-z-]*[.]tsv' <<<"$args" | head -1)"
    if [[ -n "${FAKE_APP_DATA:-}" ]]; then
      mkdir -p "$FAKE_APP_DATA"; cat > "$FAKE_APP_DATA/$name"
    else cat > /dev/null; fi ;;
  *) echo "unexpected docker call: $args" >&2; exit 64 ;;
esac
"""


def _stamp(days_ago: float) -> str:
    return (datetime.now(UTC) - timedelta(days=days_ago)).strftime("%Y%m%dT%H%M%SZ")


def _old_backup(folder: Path, days_ago: float) -> Path:
    path = folder / f"medextract-{_stamp(days_ago)}.mxb"
    path.write_bytes(b"locked")
    return path


def _run(script: str, *args, env=None, cwd=None):
    return subprocess.run(
        ["bash", str(SCRIPTS / script), *map(str, args)],
        capture_output=True, text=True, env={**os.environ, **(env or {})}, cwd=cwd, timeout=60,
    )  # fmt: skip


@pytest.fixture
def fake_docker(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text(FAKE_DOCKER, encoding="utf-8")
    docker.chmod(docker.stat().st_mode | stat.S_IXUSR)
    return {"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}


def _records(folder: Path) -> list[dict]:
    lines = (folder / "backup-record.tsv").read_text(encoding="utf-8").splitlines()
    names = lines[0].split("\t")
    return [dict(zip(names, line.split("\t"), strict=True)) for line in lines[1:]]


def test_backups_past_the_retention_period_are_removed_and_newer_ones_kept(tmp_path):
    kept = [_old_backup(tmp_path, days) for days in (0, 1, 29)]
    gone = [_old_backup(tmp_path, days) for days in (31, 45, 400)]
    other = tmp_path / "notes.txt"
    other.write_text("not a backup", encoding="utf-8")
    done = _run("backup_prune.sh", tmp_path, 30)
    assert done.returncode == 0 and done.stdout.strip() == "3"
    assert all(path.exists() for path in kept) and not any(path.exists() for path in gone)
    assert other.exists()


def test_age_comes_from_the_name_so_a_copied_old_backup_is_still_old(tmp_path):
    for days in (0, 1, 2):
        _old_backup(tmp_path, days)
    old = _old_backup(tmp_path, 90)
    os.utime(old)  # touched just now, as a copy would be
    assert _run("backup_prune.sh", tmp_path, 30).stdout.strip() == "1"
    assert not old.exists()


def test_the_newest_backups_are_never_removed_however_old(tmp_path):
    # Backups stopped working two months ago. The last good ones must stay.
    old = [_old_backup(tmp_path, days) for days in (60, 61, 62, 63, 64)]
    assert _run("backup_prune.sh", tmp_path, 30).stdout.strip() == "2"
    assert [path.exists() for path in old] == [True, True, True, False, False]
    assert _run("backup_prune.sh", tmp_path, 30, 1).stdout.strip() == "2"
    assert [path.exists() for path in old] == [True, False, False, False, False]


@pytest.mark.parametrize("days", ["0", "-1", "thirty", "1.5", ""])
def test_a_retention_period_that_is_not_a_number_of_days_removes_nothing(tmp_path, days):
    old = _old_backup(tmp_path, 400)
    done = _run("backup_prune.sh", tmp_path, days)
    assert done.returncode == 2 and "whole number of days" in done.stderr
    assert old.exists()


def test_a_backup_run_is_recorded_with_its_checksum_and_old_ones_are_removed(
    tmp_path, fake_docker
):
    import hashlib

    backups = tmp_path / "backups"
    backups.mkdir()
    for days in (1, 2, 3, 40, 50):
        _old_backup(backups, days)
    uploaded = tmp_path / "uploaded.txt"
    upload = tmp_path / "upload.sh"
    upload.write_text(f'#!/bin/sh\necho "$1" >> {uploaded}\n', encoding="utf-8")
    upload.chmod(0o755)
    env = {**fake_docker, "BACKUP_DIR": str(backups), "BACKUP_UPLOAD_COMMAND": str(upload)}
    done = _run("backup.sh", env=env)
    assert done.returncode == 0, done.stderr

    (record,) = _records(backups)
    made = backups / record["file"]
    assert record["result"] == "ok" and made.is_file()
    assert record["sha256"] == hashlib.sha256(made.read_bytes()).hexdigest()
    assert record["bytes"] == str(made.stat().st_size)
    assert record["copied_off"] == "yes" and uploaded.read_text().strip() == str(made)
    assert record["removed"] == "2" and record["note"] == "kept 30 days"
    assert len(list(backups.glob("medextract-*.mxb"))) == 4
    assert not list(backups.glob("*.partial"))


def test_the_retention_period_is_a_setting(tmp_path, fake_docker):
    backups = tmp_path / "backups"
    backups.mkdir()
    for days in (1, 2, 3, 8, 40):
        _old_backup(backups, days)
    env = {**fake_docker, "BACKUP_DIR": str(backups), "BACKUP_KEEP_DAYS": "7"}
    assert _run("backup.sh", env=env).returncode == 0
    (record,) = _records(backups)
    assert record["removed"] == "2" and record["note"] == "kept 7 days"
    assert record["copied_off"] == "no"
    bad = _run("backup.sh", env={**env, "BACKUP_KEEP_DAYS": "forever"})
    assert bad.returncode == 2 and "BACKUP_KEEP_DAYS" in bad.stderr


def test_a_failed_backup_is_recorded_someone_is_told_and_nothing_is_removed(
    tmp_path, fake_docker
):
    backups = tmp_path / "backups"
    backups.mkdir()
    old = [_old_backup(backups, days) for days in (1, 2, 3, 40, 50)]
    told = tmp_path / "told.txt"
    alert = tmp_path / "alert.sh"
    alert.write_text(f'#!/bin/sh\necho "$1" > {told}\n', encoding="utf-8")
    alert.chmod(0o755)
    env = {
        **fake_docker, "BACKUP_DIR": str(backups), "FAKE_FAIL": "db",
        "BACKUP_ALERT_COMMAND": str(alert),
    }  # fmt: skip
    done = _run("backup.sh", env=env)
    assert done.returncode != 0 and "FAILED while copying the database" in done.stderr
    (record,) = _records(backups)
    assert record["result"] == "failed" and record["note"] == "stopped while copying the database"
    assert "backup failed" in told.read_text() and "copying the database" in told.read_text()
    # A failed run leaves no half-made file and removes no old backup.
    assert all(path.exists() for path in old)
    assert len(list(backups.iterdir())) == len(old) + 2  # the record and the lock



def test_the_daily_timer_runs_the_backup_script_with_its_settings_file(tmp_path):
    units = tmp_path / "units"
    env = {"BACKUP_SCHEDULE_UNIT_DIR": str(units)}
    done = _run("backup_schedule.sh", "install", "--at", "03:15", env=env)
    assert done.returncode == 0, done.stderr
    timer = (units / "medextract-backup.timer").read_text(encoding="utf-8")
    service = (units / "medextract-backup.service").read_text(encoding="utf-8")
    assert "OnCalendar=*-*-* 03:15:00" in timer
    # A backup missed while the machine was off runs at the next start.
    assert "Persistent=true" in timer and "WantedBy=timers.target" in timer
    assert f"ExecStart=/usr/bin/env bash {ROOT}/scripts/backup.sh" in service
    assert f"EnvironmentFile=-{ROOT}/backup.env" in service and "Type=oneshot" in service

    shown = _run("backup_schedule.sh", "install", "--print", env={**env, "X": "1"})
    assert "OnCalendar=*-*-* 02:30:00" in shown.stdout
    assert "03:15" in timer  # --print changed nothing

    assert _run("backup_schedule.sh", "remove", env=env).returncode == 0
    assert not list(units.iterdir())
    for bad in ("25:00", "3am", "0230"):
        assert _run("backup_schedule.sh", "install", "--at", bad, env=env).returncode == 2


def test_status_warns_when_the_newest_good_backup_is_too_old(tmp_path):
    units = tmp_path / "units"
    backups = tmp_path / "backups"
    backups.mkdir()
    env = {"BACKUP_SCHEDULE_UNIT_DIR": str(units), "BACKUP_DIR": str(backups)}
    none = _run("backup_schedule.sh", "status", env=env)
    assert none.returncode == 1
    assert "NOT installed" in none.stdout and "none recorded" in none.stdout

    _run("backup_schedule.sh", "install", env=env)
    head = "when\tresult\tfile\tbytes\tsha256\tcopied_off\tremoved\tnote\n"
    good = f"{_stamp(0.1)}\tok\tmedextract-x.mxb\t10\tabc\tyes\t0\tkept 30 days\n"
    (backups / "backup-record.tsv").write_text(head + good, encoding="utf-8")
    fresh = _run("backup_schedule.sh", "status", env=env)
    assert fresh.returncode == 0, fresh.stdout
    assert "daily backup at 02:30" in fresh.stdout and "2 hours ago" in fresh.stdout

    stale = f"{_stamp(3)}\tok\tmedextract-y.mxb\t10\tabc\tno\t0\tkept 30 days\n"
    failed = f"{_stamp(0.1)}\tfailed\t-\t-\t-\t-\t-\tstopped while copying the database\n"
    (backups / "backup-record.tsv").write_text(head + stale + failed, encoding="utf-8")
    late = _run("backup_schedule.sh", "status", env=env)
    assert late.returncode == 1
    assert "FAILED (stopped while copying the database)" in late.stdout
    assert "older than 36 hours" in late.stdout


def test_each_backup_is_copied_to_a_second_volume_checked_and_kept_30_days_there(
    tmp_path, fake_docker
):
    import hashlib

    backups, volume, app_data = tmp_path / "backups", tmp_path / "volume", tmp_path / "app"
    backups.mkdir()
    volume.mkdir()
    old_copies = [_old_backup(volume, days) for days in (1, 2, 3, 31, 60)]
    env = {
        **fake_docker, "BACKUP_DIR": str(backups), "FAKE_APP_DATA": str(app_data),
        "BACKUP_UPLOAD_COMMAND": f"bash {SCRIPTS / 'backup_copy.sh'}",
        "BACKUP_COPY_DIR": str(volume),
    }  # fmt: skip
    # Both folders are on one disk here, which the copy refuses by default.
    refused = _run("backup.sh", env=env)
    assert refused.returncode != 0 and "same disk" in refused.stderr
    assert _records(backups)[-1]["note"] == "stopped while copying the backup off this machine"

    done = _run("backup.sh", env={**env, "BACKUP_COPY_SAME_DISK_OK": "1"})
    assert done.returncode == 0, done.stderr
    record = _records(backups)[-1]
    assert record["result"] == "ok" and record["copied_off"] == "yes"
    copy = volume / record["file"]
    assert hashlib.sha256(copy.read_bytes()).hexdigest() == record["sha256"]
    assert not list(volume.glob("*.partial"))
    # The second volume has its own 30 day rule, and the record goes with it.
    assert [path.exists() for path in old_copies] == [True, True, True, False, False]
    written = (backups / "backup-record.tsv").read_text()
    assert (volume / "backup-record.tsv").read_text() == written
    # The app was handed the same record for the admin's screen.
    assert (app_data / "backup-record.tsv").read_text() == written


def test_a_copy_needs_a_mounted_folder_and_a_sane_retention_period(tmp_path):
    source = _old_backup(tmp_path, 0)
    missing = _run("backup_copy.sh", source, env={"BACKUP_COPY_DIR": ""})
    assert missing.returncode == 2 and "BACKUP_COPY_DIR" in missing.stderr
    gone = _run("backup_copy.sh", source, env={"BACKUP_COPY_DIR": str(tmp_path / "not-mounted")})
    assert gone.returncode == 1 and "Is the volume mounted?" in gone.stderr
    volume = tmp_path / "volume"
    volume.mkdir()
    env = {"BACKUP_COPY_DIR": str(volume), "BACKUP_COPY_SAME_DISK_OK": "1"}
    bad = _run("backup_copy.sh", source, env={**env, "BACKUP_COPY_KEEP_DAYS": "0"})
    assert bad.returncode == 2 and not list(volume.iterdir())
    assert _run("backup_copy.sh", source, env=env).returncode == 0
    assert (volume / source.name).read_bytes() == source.read_bytes()
