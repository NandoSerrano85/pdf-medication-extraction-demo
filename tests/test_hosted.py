"""The start command for a host that ends HTTPS itself (medextract.hosted)."""

from __future__ import annotations

import stat

import yaml

from medextract.auth import UserStore, verify_password
from medextract.cli import serve_problems
from medextract.hosted import account_passwords, main, prepare

GOOD = {
    "MEDEXTRACT_PASSWORD_ADJUSTER": "orchard-lantern-41",
    "MEDEXTRACT_PASSWORD_NURSE": "harbor-violin-72",
    "MEDEXTRACT_PASSWORD_ADMIN": "meadow-compass-09",
}


def test_passwords_must_be_set_long_distinct_and_not_the_published_ones():
    found, problems = account_passwords(GOOD)
    assert problems == []
    assert set(found) == {"adjuster", "nurse", "admin"}

    _, problems = account_passwords({})
    assert len(problems) == 3

    _, problems = account_passwords({**GOOD, "MEDEXTRACT_PASSWORD_NURSE": "nurse-demo"})
    assert problems == ["MEDEXTRACT_PASSWORD_NURSE is a published demo password: choose another"]

    _, problems = account_passwords({**GOOD, "MEDEXTRACT_PASSWORD_ADMIN": "short"})
    assert problems == ["MEDEXTRACT_PASSWORD_ADMIN needs at least 12 characters"]

    same = dict.fromkeys(GOOD, "orchard-lantern-41")
    assert account_passwords(same)[1] == ["give each account a different password"]


def test_prepare_makes_keys_once_and_accounts_every_start(tmp_path):
    passwords, _ = account_passwords(GOOD)
    settings = prepare(tmp_path, passwords)
    secret_dir = tmp_path / "secrets"
    session_key = (secret_dir / "session.key").read_text()
    data_key = (secret_dir / "data.key").read_text()
    assert len(session_key.strip()) >= 32
    for name in ("session.key", "data.key", "users.yaml"):
        assert stat.S_IMODE((secret_dir / name).stat().st_mode) == 0o400
    assert stat.S_IMODE(secret_dir.stat().st_mode) == 0o700
    for folder in ("outputs", "review", "inbox"):
        assert (tmp_path / folder).is_dir()

    users = yaml.safe_load((secret_dir / "users.yaml").read_text())["users"]
    assert [user["role"] for user in users] == ["adjuster", "clinician", "admin"]
    assert verify_password("harbor-violin-72", users[1]["password_hash"])
    assert "harbor-violin-72" not in (secret_dir / "users.yaml").read_text()

    # A second start keeps the keys and takes a changed password.
    passwords["nurse"] = "another-password-55"
    assert prepare(tmp_path, passwords) == settings
    assert (secret_dir / "session.key").read_text() == session_key
    assert (secret_dir / "data.key").read_text() == data_key
    users = yaml.safe_load((secret_dir / "users.yaml").read_text())["users"]
    assert verify_password("another-password-55", users[1]["password_hash"])
    assert not verify_password("harbor-violin-72", users[1]["password_hash"])


def test_prepared_settings_satisfy_the_public_address_checks(tmp_path, monkeypatch):
    for name in ("MEDEXTRACT_SECRET", "MEDEXTRACT_SECRET_FILE", "MEDEXTRACT_COOKIE_SECURE",
                 "MEDEXTRACT_USERS", "MEDEXTRACT_TLS_AT_EDGE"):  # fmt: skip
        monkeypatch.delenv(name, raising=False)
    # The edge setting alone removes only the HTTPS requirement.
    monkeypatch.setenv("MEDEXTRACT_TLS_AT_EDGE", "1")
    assert len(serve_problems("0.0.0.0", tls=False)) == 3
    for name, value in prepare(tmp_path, account_passwords(GOOD)[0]).items():
        monkeypatch.setenv(name, value)
    assert serve_problems("0.0.0.0", tls=False) == []


def test_main_refuses_to_start_without_passwords(tmp_path, monkeypatch, capsys):
    for name in GOOD:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("MEDEXTRACT_HOSTED_DATA", str(tmp_path))
    assert main() == 2
    assert "will not start" in capsys.readouterr().err
    assert not (tmp_path / "secrets").exists()


def test_the_doctor_account_is_made_only_when_its_password_is_set(tmp_path):
    found, problems = account_passwords(GOOD)
    assert problems == [] and "doctor" not in found
    with_doctor = {**GOOD, "MEDEXTRACT_PASSWORD_DOCTOR": "meadow-lantern-31"}
    found, problems = account_passwords(with_doctor)
    assert problems == [] and found["doctor"] == "meadow-lantern-31"
    _, problems = account_passwords({**GOOD, "MEDEXTRACT_PASSWORD_DOCTOR": "doctor-demo"})
    assert problems == ["MEDEXTRACT_PASSWORD_DOCTOR is a published demo password: choose another"]
    prepare(tmp_path, found)
    doctor = UserStore(tmp_path / "secrets" / "users.yaml").authenticate(
        "doctor", "meadow-lantern-31"
    )
    assert doctor.role == "doctor" and doctor.prescriber_names == ("Dr. Luis Ortega",)


def test_the_loader_account_exists_only_while_its_password_is_set(tmp_path):
    with_loader = {**GOOD, "MEDEXTRACT_PASSWORD_LOADER": "quarry-pelican-88-load"}
    found, problems = account_passwords(with_loader)
    assert problems == [] and found["loader"] == "quarry-pelican-88-load"
    prepare(tmp_path, found)
    users = UserStore(tmp_path / "secrets" / "users.yaml")
    assert users.authenticate("loader", "quarry-pelican-88-load").role == "clinician"
    # Started again without the variable, the account is gone.
    prepare(tmp_path, account_passwords(GOOD)[0])
    users = UserStore(tmp_path / "secrets" / "users.yaml")
    assert users.authenticate("loader", "quarry-pelican-88-load") is None


def test_a_bulk_load_can_be_removed_and_later_uploads_are_kept(tmp_path, capsys):
    from datetime import UTC, datetime, timedelta

    from medextract.auth import log_access, read_access_log
    from medextract.hosted import clear_uploads

    inbox, outputs, review = (tmp_path / name for name in ("inbox", "outputs", "review"))
    for folder in (inbox, outputs, review):
        folder.mkdir()

    def add(case_id: str, user: str) -> None:
        (inbox / f"{case_id}.pdf").write_bytes(b"%PDF")
        (inbox / f".{case_id}.name.json").write_text('{"name": "x.pdf"}')
        (outputs / case_id).mkdir()
        (outputs / case_id / "extraction.json").write_text("{}")
        (review / f"{case_id}.review.json").write_text("{}")
        log_access(review, action="upload", username=user, role="clinician", case_id=case_id)

    add("packet-aaaaaaaaaaaa", "loader")
    add("packet-bbbbbbbbbbbb", "nurse")
    soon = (datetime.now(UTC) + timedelta(minutes=5)).isoformat()
    past = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()

    # Nothing without a setting, with a time that cannot be read, or for
    # uploads made after the moment named.
    assert clear_uploads(tmp_path, "") == 0
    assert clear_uploads(tmp_path, "loader,yesterday") == 0
    assert clear_uploads(tmp_path, "loader,2026-12-18T21:00:00") == 0
    assert clear_uploads(tmp_path, f"loader,{past}") == 0
    assert (inbox / "packet-aaaaaaaaaaaa.pdf").exists()

    assert clear_uploads(tmp_path, f"loader,{soon}") == 1
    assert not list(inbox.glob("*aaaaaaaaaaaa*")) and not (outputs / "packet-aaaaaaaaaaaa").exists()
    assert not list(review.glob("packet-aaaaaaaaaaaa*"))
    # Someone else's upload is untouched, and the removal is on the log.
    assert (inbox / "packet-bbbbbbbbbbbb.pdf").exists()
    assert (outputs / "packet-bbbbbbbbbbbb").exists()
    assert read_access_log(review)[-1]["action"] == "uploads_removed"
    # Run again, it finds nothing left to remove.
    assert clear_uploads(tmp_path, f"loader,{soon}") == 0
    capsys.readouterr()
