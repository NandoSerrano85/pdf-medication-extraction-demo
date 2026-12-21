"""Sign-in, roles, and the access log."""

import json
import time

from medextract.auth import (
    SESSION_SECONDS,
    User,
    hash_password,
    issue_session,
    read_session,
    verify_password,
)
from test_api_and_llm import PASSWORDS, _client, sign_in

PROTECTED_GETS = [
    "/api/cases",
    "/api/cases/mini-case",
    "/api/cases/mini-case/pages/1.png",
    "/api/rules",
    "/api/me",
    "/api/access-log",
]


def _log(tmp_path) -> list[dict]:
    path = tmp_path / "review" / "access.jsonl"
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


def _med_id(client) -> str:
    return client.get("/api/cases/mini-case").json()["extraction"]["medications"][0]["id"]


def test_password_hashes_verify_and_differ():
    first, second = hash_password("correct horse"), hash_password("correct horse")
    assert first != second
    assert verify_password("correct horse", first)
    assert not verify_password("wrong horse", first)
    assert not verify_password("correct horse", "not-a-hash")


def test_session_tokens_expire_and_reject_tampering():
    user = User(username="nurse", name="Noor", role="clinician")
    token = issue_session(user, b"key")
    assert read_session(token, b"key") == "nurse"
    assert read_session(token, b"other-key") is None
    assert read_session(token, b"key", now=time.time() + SESSION_SECONDS + 5) is None
    body, signature = token.split(".")
    forged = issue_session(User(username="admin", name="", role="admin"), b"guess").split(".")[0]
    assert read_session(f"{forged}.{signature}", b"key") is None
    assert read_session(body, b"key") is None
    assert read_session(None, b"key") is None


def test_everything_but_health_needs_a_session(tmp_path):
    client = _client(tmp_path, user=None)
    assert client.get("/api/health").status_code == 200
    for path in PROTECTED_GETS:
        assert client.get(path).status_code == 401, path
    assert client.post("/api/cases/mini-case/reset").status_code == 401
    locate = client.post("/api/cases/mini-case/locate", json={"page": 1, "q": "Lisinopril"})
    assert locate.status_code == 401
    # The text looked for never travels in an address, where logs would keep it.
    assert client.get("/api/cases/mini-case/locate?page=1&q=Lisinopril").status_code in {401, 405}
    decision = client.post(
        "/api/cases/mini-case/decisions",
        json={"medication_id": "x", "field": "dose", "action": "approve"},
    )
    assert decision.status_code == 401


def test_wrong_password_and_unknown_user_look_the_same(tmp_path):
    client = _client(tmp_path, user=None)
    wrong = client.post("/api/login", json={"username": "nurse", "password": "nope"})
    unknown = client.post("/api/login", json={"username": "nobody", "password": "nope"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()
    assert client.get("/api/cases").status_code == 401
    assert [entry["action"] for entry in _log(tmp_path)] == ["login_failed", "login_failed"]


def test_repeated_failures_lock_the_username_even_with_the_right_password(tmp_path):
    client = _client(tmp_path, user=None)
    for _ in range(5):
        client.post("/api/login", json={"username": "nurse", "password": "nope"})
    locked = client.post("/api/login", json={"username": "nurse", "password": PASSWORDS["nurse"]})
    assert locked.status_code == 429
    # Another account is unaffected.
    assert sign_in(client, "adjuster").get("/api/me").json()["user"]["role"] == "adjuster"


def test_cookie_is_httponly_and_samesite_strict(tmp_path):
    client = _client(tmp_path, user=None)
    response = client.post("/api/login", json={"username": "nurse", "password": PASSWORDS["nurse"]})
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie
    assert "samesite=strict" in cookie
    assert PASSWORDS["nurse"] not in response.text


def test_adjuster_can_read_but_not_change_values(tmp_path):
    client = _client(tmp_path, user="adjuster")
    med_id = _med_id(client)
    assert client.get("/api/cases/mini-case/pages/1.png").status_code == 200
    edit = client.post(
        "/api/cases/mini-case/decisions",
        json={"medication_id": med_id, "field": "dose", "action": "edit", "value": "20 mg"},
    )
    assert edit.status_code == 403
    assert client.post("/api/cases/mini-case/reset").status_code == 403
    assert client.get("/api/access-log").status_code == 403
    dose = client.get("/api/cases/mini-case").json()["extraction"]["medications"][0]["dose"]
    assert dose["normalized"] == "10 mg"
    denied = [entry for entry in _log(tmp_path) if entry["action"] == "denied"]
    assert [entry["detail"] for entry in denied] == ["review", "review", "access_log"]
    assert {entry["user"] for entry in denied} == {"adjuster"}


def test_clinician_edit_is_recorded_under_the_signed_in_name(tmp_path):
    client = _client(tmp_path, user="nurse")
    saved = client.post(
        "/api/cases/mini-case/decisions",
        json={
            "medication_id": _med_id(client),
            "field": "dose",
            "action": "edit",
            "value": "20 mg",
            "reviewer": "dr-impostor",
        },
    )
    assert saved.status_code == 200
    assert saved.json()["audit"][-1]["reviewer"] == "nurse"
    assert client.get("/api/access-log").status_code == 403


def test_views_are_logged_with_user_case_and_page(tmp_path):
    client = _client(tmp_path, user="nurse")
    client.get("/api/cases/mini-case")
    page = client.get("/api/cases/mini-case/pages/1.png")
    assert page.headers["cache-control"] == "private, no-store"
    client.post("/api/logout")
    assert client.get("/api/cases").status_code == 401

    admin = sign_in(client, "admin")
    entries = admin.get("/api/access-log").json()["entries"]
    seen = [(e["action"], e["user"], e["case_id"], e["page"]) for e in entries]
    assert seen == [
        ("login", "nurse", None, None),
        ("view_case", "nurse", "mini-case", None),
        ("view_page", "nurse", "mini-case", 1),
        ("logout", "nurse", None, None),
        ("login", "admin", None, None),
    ]
    assert all(entry["ts"] for entry in entries)


def test_a_removed_account_loses_its_session(tmp_path):
    users = tmp_path / "users.yaml"
    users.write_text(
        "users:\n  - username: temp\n    name: Temp\n    role: clinician\n"
        f"    password_hash: {hash_password('temp-password')}\n",
        encoding="utf-8",
    )
    from fastapi.testclient import TestClient

    from medextract.api import create_app

    client = TestClient(
        create_app(
            root=tmp_path, reviews=tmp_path / "review", inbox=tmp_path / "inbox", users=users
        )
    )
    assert (
        client.post(
            "/api/login", json={"username": "temp", "password": "temp-password"}
        ).status_code
        == 200
    )
    assert client.get("/api/me").status_code == 200
    time.sleep(0.02)
    users.write_text("users: []\n", encoding="utf-8")
    assert client.get("/api/me").status_code == 401


# -- idle sign-out, ending a session on the server, and the newer log entries --


def _cookie_session(client):
    from medextract.auth import COOKIE, open_session

    return open_session(client.cookies.get(COOKIE), b"test-secret-key-for-sessions-0001")


def _secret_client(tmp_path, monkeypatch, user="nurse"):
    """A client whose signing key the test knows, so it can make old cookies."""

    monkeypatch.setenv("MEDEXTRACT_SECRET", "test-secret-key-for-sessions-0001")
    return _client(tmp_path, user=user)


def _age_cookie(client, *, seen_ago: int, username: str = "nurse") -> None:
    """Replace the cookie with the same session, last seen ``seen_ago`` seconds back."""

    from medextract.auth import COOKIE

    session = _cookie_session(client)
    user = User(username=username, name="", role="clinician")
    token = issue_session(
        user, b"test-secret-key-for-sessions-0001", now=time.time() - seen_ago, renew=session
    )
    client.cookies.clear()
    # Same domain and path as the server's own cookie, so a renewal replaces it.
    client.cookies.set(COOKIE, token, domain="testserver.local", path="/")


def test_a_session_ends_after_fifteen_idle_minutes():
    from medextract.auth import open_session

    user = User(username="nurse", name="Noor", role="clinician")
    token = issue_session(user, b"key")
    assert open_session(token, b"key", now=time.time() + 14 * 60) is not None
    assert open_session(token, b"key", now=time.time() + 16 * 60) is None
    assert read_session(token, b"key", now=time.time() + 16 * 60) is None


def test_idle_minutes_come_from_the_environment(monkeypatch):
    from medextract.auth import idle_seconds, open_session

    assert idle_seconds() == 15 * 60
    monkeypatch.setenv("MEDEXTRACT_IDLE_MINUTES", "5")
    assert idle_seconds() == 300
    token = issue_session(User(username="nurse", name="", role="clinician"), b"key")
    assert open_session(token, b"key", now=time.time() + 6 * 60) is None
    monkeypatch.setenv("MEDEXTRACT_IDLE_MINUTES", "0")
    try:
        idle_seconds()
    except RuntimeError as exc:
        assert "more than zero" in str(exc)
    else:
        raise AssertionError("an idle time of zero must be refused")


def test_an_idle_browser_is_signed_out_by_the_server(tmp_path, monkeypatch):
    client = _secret_client(tmp_path, monkeypatch)
    assert client.get("/api/me").json()["idle_seconds"] == 15 * 60
    _age_cookie(client, seen_ago=14 * 60)
    assert client.get("/api/cases").status_code == 200
    _age_cookie(client, seen_ago=16 * 60)
    before = len(_log(tmp_path))
    assert client.get("/api/cases").status_code == 401
    assert client.get("/api/me").status_code == 401
    # Written to the log once, however many requests the idle browser sends.
    added = _log(tmp_path)[before:]
    assert [(e["action"], e["user"], e["detail"]) for e in added] == [("logout", "nurse", "idle")]


def test_activity_renews_the_session_but_never_past_eight_hours(tmp_path, monkeypatch):
    client = _secret_client(tmp_path, monkeypatch)
    first = _cookie_session(client)
    # A request soon after sign-in does not rewrite the cookie.
    assert "set-cookie" not in client.get("/api/me").headers
    _age_cookie(client, seen_ago=10 * 60)
    response = client.get("/api/cases")
    assert "medextract_session" in response.headers["set-cookie"]
    assert "HttpOnly" in response.headers["set-cookie"]
    renewed = _cookie_session(client)
    assert renewed.sid == first.sid
    assert renewed.expires == first.expires
    assert renewed.issued == first.issued
    assert time.time() - renewed.seen < 5
    # A page image is a plain Response. It renews the session too.
    _age_cookie(client, seen_ago=10 * 60)
    assert "set-cookie" in client.get("/api/cases/mini-case/pages/1.png").headers


def test_a_copied_cookie_stops_working_after_sign_out(tmp_path):
    from medextract.auth import COOKIE

    client = _client(tmp_path)
    copied = client.cookies.get(COOKIE)
    assert client.post("/api/logout").status_code == 200
    client.cookies.clear()
    client.cookies.set(COOKIE, copied)
    assert client.get("/api/cases").status_code == 401
    # A new sign-in by the same person works.
    client.cookies.clear()
    sign_in(client, "nurse")
    assert client.get("/api/cases").status_code == 200


def test_an_operator_can_end_one_persons_sessions_or_everyones(tmp_path, monkeypatch):
    from medextract.auth import SessionEnds

    nurse = _client(tmp_path)
    reviews = tmp_path / "review"
    past = time.time() - 30
    # Sessions that began before the cut-off are ended. These began after it.
    SessionEnds(reviews).end_user("nurse", now=past)
    assert nurse.get("/api/cases").status_code == 200

    monkeypatch.setattr(SessionEnds, "_CACHE_SECONDS", 0.0)
    SessionEnds(reviews).end_user("adjuster", now=time.time() + 1)
    assert nurse.get("/api/cases").status_code == 200
    SessionEnds(reviews).end_user("nurse", now=time.time() + 1)
    assert nurse.get("/api/cases").status_code == 401

    other = _client(tmp_path, user="adjuster")
    SessionEnds(reviews).end_all(now=time.time() + 1)
    assert other.get("/api/cases").status_code == 401


def test_sessions_command_ends_sessions_and_logs_it(tmp_path, monkeypatch, capsys):
    from medextract.auth import SessionEnds
    from medextract.cli import main

    client = _client(tmp_path)
    monkeypatch.setenv("MEDEXTRACT_REVIEW", str(tmp_path / "review"))
    monkeypatch.setattr(SessionEnds, "_CACHE_SECONDS", 0.0)
    assert main(["sessions", "end", "--user", "Nurse"]) == 0
    assert "nurse" in capsys.readouterr().out
    assert client.get("/api/cases").status_code == 401
    assert _log(tmp_path)[-1]["action"] == "sessions_ended"
    assert _log(tmp_path)[-1]["detail"] == "nurse"


def test_sign_ins_are_logged_with_their_network_address(tmp_path, monkeypatch):
    client = _client(tmp_path, user=None)
    client.post("/api/login", json={"username": "nurse", "password": "wrong"})
    sign_in(client, "nurse")
    failed, ok = _log(tmp_path)[-2:]
    assert (failed["action"], ok["action"]) == ("login_failed", "login")
    assert failed["addr"] == ok["addr"] == "testclient"
    # A forwarded address is believed only when a proxy is declared.
    client.post(
        "/api/login",
        json={"username": "nurse", "password": PASSWORDS["nurse"]},
        headers={"X-Forwarded-For": "203.0.113.9"},
    )
    assert _log(tmp_path)[-1]["addr"] == "testclient"
    monkeypatch.setenv("MEDEXTRACT_TRUST_FORWARDED", "1")
    client.post(
        "/api/login",
        json={"username": "nurse", "password": PASSWORDS["nurse"]},
        headers={"X-Forwarded-For": "198.51.100.1, 203.0.113.9"},
    )
    assert _log(tmp_path)[-1]["addr"] == "203.0.113.9"


def test_highlight_lookups_and_log_reads_are_logged(tmp_path):
    client = _client(tmp_path)
    looked = client.post("/api/cases/mini-case/locate", json={"page": 1, "q": "Lisinopril"})
    assert looked.status_code == 200
    entry = _log(tmp_path)[-1]
    assert (entry["action"], entry["case_id"], entry["page"]) == ("locate", "mini-case", 1)
    # The text that was looked for is not kept.
    assert "Lisinopril" not in json.dumps(entry)

    admin = _client(tmp_path, user="admin")
    assert admin.get("/api/access-log").status_code == 200
    entry = _log(tmp_path)[-1]
    assert (entry["action"], entry["user"]) == ("view_access_log", "admin")


def test_an_idle_sign_out_is_named_in_the_log(tmp_path):
    client = _client(tmp_path)
    assert client.post("/api/logout?reason=idle").status_code == 200
    entry = _log(tmp_path)[-1]
    assert (entry["action"], entry["detail"]) == ("logout", "idle")
