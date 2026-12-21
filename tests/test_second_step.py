"""The second sign-in step: a six-digit code from an authenticator app."""

import pytest
from fastapi.testclient import TestClient

from medextract.api import create_app
from medextract.auth import (
    UsedCodes,
    hash_password,
    new_totp_secret,
    password_problem,
    totp_code,
    totp_step,
    totp_uri,
)
from medextract.cli import main
from test_auth import _log

# The shared secret and the times from RFC 6238, appendix B (SHA-1 rows).
RFC_SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
PASSWORD = "a long enough pass phrase"


@pytest.mark.parametrize(
    ("at", "code"),
    [(59, "287082"), (1111111109, "081804"), (1234567890, "005924"), (2000000000, "279037")],
)
def test_codes_match_the_published_standard(at, code):
    assert totp_code(RFC_SECRET, at) == code


def test_a_code_is_accepted_half_a_minute_either_side_and_no_further():
    now = 1_700_000_000
    for drift in (-30, 0, 30):
        assert totp_step(RFC_SECRET, totp_code(RFC_SECRET, now + drift), now) is not None
    assert totp_step(RFC_SECRET, totp_code(RFC_SECRET, now + 90), now) is None
    assert totp_step(RFC_SECRET, totp_code(RFC_SECRET, now - 90), now) is None
    # Spaces typed between the digits are fine. Anything else is not a code.
    code = totp_code(RFC_SECRET, now)
    assert totp_step(RFC_SECRET, f"{code[:3]} {code[3:]}", now) is not None
    for junk in ("", "12345", "1234567", "abcdef"):
        assert totp_step(RFC_SECRET, junk, now) is None
    assert totp_step("not base32 !", code, now) is None


def test_new_secrets_are_long_random_and_fit_an_authenticator_app():
    first, second = new_totp_secret(), new_totp_secret()
    assert first != second and len(first) == 32
    uri = totp_uri(first, "nurse")
    assert uri.startswith("otpauth://totp/MedExtract%3Anurse?secret=" + first)
    assert totp_step(first, totp_code(first)) is not None


def test_a_code_works_once_per_person(tmp_path):
    used = UsedCodes(tmp_path)
    assert used.use("nurse", 100) is True
    assert used.use("nurse", 100) is False
    # An earlier code cannot be used after a later one.
    assert used.use("nurse", 99) is False
    assert used.use("nurse", 101) is True
    # Another person's codes are their own, and another process sees the same.
    assert used.use("admin", 100) is True
    assert UsedCodes(tmp_path).use("nurse", 101) is False


def _app(tmp_path, *, with_code=True):
    users = tmp_path / "users.yaml"
    secret = new_totp_secret()
    users.write_text(
        "users:\n  - username: temp\n    name: Temp\n    role: clinician\n"
        f"    password_hash: {hash_password(PASSWORD)}\n"
        + (f"    totp_secret: {secret}\n" if with_code else "")
        + "  - username: boss\n    name: Boss\n    role: admin\n"
        f"    password_hash: {hash_password(PASSWORD)}\n",
        encoding="utf-8",
    )
    app = create_app(
        root=tmp_path, reviews=tmp_path / "review", inbox=tmp_path / "inbox", users=users
    )
    return TestClient(app), secret


def _sign_in(client, code=None, username="temp"):
    body = {"username": username, "password": PASSWORD}
    if code is not None:
        body["code"] = code
    return client.post("/api/login", json=body)


def test_the_right_password_alone_does_not_sign_in(tmp_path):
    client, secret = _app(tmp_path)
    asked = _sign_in(client)
    assert asked.status_code == 401
    assert asked.headers["x-second-step"] == "code"
    assert "set-cookie" not in asked.headers
    assert client.get("/api/me").status_code == 401
    # Being asked for the code is not a failed sign-in.
    assert [e["action"] for e in _log(tmp_path)] == []

    done = _sign_in(client, totp_code(secret))
    assert done.status_code == 200
    assert client.get("/api/me").json()["user"]["username"] == "temp"


def test_a_wrong_password_never_reveals_that_a_code_is_needed(tmp_path):
    client, secret = _app(tmp_path)
    wrong = client.post(
        "/api/login", json={"username": "temp", "password": "nope", "code": totp_code(secret)}
    )
    assert wrong.status_code == 401
    assert "x-second-step" not in wrong.headers
    assert wrong.json()["detail"] == "Wrong username or password"


def test_a_wrong_code_is_refused_logged_and_counts_toward_the_lock(tmp_path):
    client, secret = _app(tmp_path)
    right = totp_code(secret)
    wrong = str((int(right) + 1) % 1_000_000).zfill(6)
    for _ in range(5):
        assert _sign_in(client, wrong).status_code == 401
    failed = [e for e in _log(tmp_path) if e["action"] == "login_failed"]
    assert len(failed) == 5 and all(e["detail"] == "wrong code" for e in failed)
    # Five wrong codes lock the username, even for the right code.
    assert _sign_in(client, right).status_code == 429


def test_the_same_code_cannot_sign_in_twice(tmp_path):
    client, secret = _app(tmp_path)
    code = totp_code(secret)
    assert _sign_in(client, code).status_code == 200
    again = _sign_in(TestClient(client.app), code)
    assert again.status_code == 401
    assert _log(tmp_path)[-1]["detail"] == "code already used"


def test_an_account_without_a_code_signs_in_unless_codes_are_required(tmp_path, monkeypatch):
    client, _secret = _app(tmp_path, with_code=False)
    assert _sign_in(client).status_code == 200

    monkeypatch.setenv("MEDEXTRACT_REQUIRE_TOTP", "1")
    refused = _sign_in(TestClient(client.app))
    assert refused.status_code == 403
    assert "no sign-in code set up" in refused.json()["detail"]
    assert _log(tmp_path)[-1]["detail"] == "no second step set up"


def test_the_admin_sees_who_has_a_code_and_never_the_secrets(tmp_path):
    client, secret = _app(tmp_path)
    assert _sign_in(client, username="boss").status_code == 200
    body = client.get("/api/accounts").json()
    assert body["code_required"] is False
    rows = {row["username"]: row for row in body["accounts"]}
    assert rows["temp"] == {
        "username": "temp", "name": "Temp", "role": "clinician",
        "second_step": True, "locked": False, "disabled": False, "source": "file",
        "sees_all": False, "recovery_codes": 0, "assigned": 0,
    }  # fmt: skip
    assert rows["boss"]["second_step"] is False
    assert secret not in str(body) and "password_hash" not in str(body)
    assert _log(tmp_path)[-1]["action"] == "view_accounts"
    # Only the admin role may read it.
    clinician = TestClient(client.app)
    assert _sign_in(clinician, totp_code(secret)).status_code == 200
    assert clinician.get("/api/accounts").status_code == 403
    assert TestClient(client.app).get("/api/accounts").status_code == 401


@pytest.mark.parametrize(
    ("password", "username", "why"),
    [
        ("short", "", "at least 12"),
        ("aaaaaaaaaaaaaaaa", "", "different characters"),
        ("nurse-and-more-words", "nurse", "username"),
        ("my-password-2026", "", "most common"),
        ("nurse2-demo-extra", "", "most common"),
    ],
)
def test_weak_passwords_are_refused_with_the_reason(password, username, why):
    assert why in password_problem(password, username)


def test_a_long_plain_pass_phrase_is_fine():
    assert password_problem("four quiet otters sing", "nurse") is None


def test_the_totp_command_makes_a_secret_and_prints_codes(monkeypatch, capsys):
    import io

    assert main(["totp", "new", "--user", "nurse"]) == 0
    printed = capsys.readouterr().out
    secret = next(
        line.split(":")[1].strip() for line in printed.splitlines() if "totp_secret:" in line
    )
    assert f"secret={secret}" in printed
    monkeypatch.setattr("sys.stdin", io.StringIO(secret + "\n"))
    assert main(["totp", "code"]) == 0
    assert totp_step(secret, capsys.readouterr().out.strip()) is not None
    assert main(["totp", "new"]) == 1
