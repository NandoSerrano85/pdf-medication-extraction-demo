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
    located = client.post("/api/cases/mini-case/locate", json={"page": 1, "text": "Lisinopril"})
    assert located.status_code == 401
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
