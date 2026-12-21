"""The encrypted database, against a real PostgreSQL from ``docker/db``.

``scripts/test_db.sh`` starts that database and runs this file. Without it
(plain ``pytest`` on a laptop) every test here is skipped.
"""

import json
import os
import subprocess
import threading
import uuid
from pathlib import Path

import pytest

from medextract.auth import log_access, read_access_log
from medextract.crypto import KeyRing
from medextract.pipeline import extract_pdf, write_outputs
from medextract.review import apply_decision, load_for_review, read_audit, read_route, route_case
from medextract.store import PostgresStore, database_store
from test_api_and_llm import _client, sign_in, write_mini_pdf

URL = os.environ.get("MEDEXTRACT_TEST_DATABASE_URL")
CONTAINER = os.environ.get("MEDEXTRACT_TEST_DB_CONTAINER")
pytestmark = pytest.mark.skipif(not URL, reason="needs the database from scripts/test_db.sh")


def _password() -> str:
    return Path(os.environ["MEDEXTRACT_TEST_DATABASE_PASSWORD_FILE"]).read_text().strip()


@pytest.fixture
def database(tmp_path, monkeypatch):
    """Point the app at the test database, as the compose file does."""

    monkeypatch.setenv("MEDEXTRACT_DATABASE_URL", URL)
    monkeypatch.setenv(
        "MEDEXTRACT_DATABASE_PASSWORD_FILE", os.environ["MEDEXTRACT_TEST_DATABASE_PASSWORD_FILE"]
    )
    monkeypatch.setenv("MEDEXTRACT_DATA_KEY_FILE", os.environ["MEDEXTRACT_TEST_DATA_KEY_FILE"])
    # The default review folder is what selects the database. It stays empty.
    monkeypatch.setenv("MEDEXTRACT_REVIEW", str(tmp_path / "unused-review-folder"))
    store = database_store()
    assert isinstance(store, PostgresStore)
    return store


def _raw(sql: str, params: tuple = ()) -> list[tuple]:
    import psycopg

    with psycopg.connect(URL, password=_password()) as connection:
        return connection.execute(sql, params).fetchall()


def _as_owner(sql: str) -> subprocess.CompletedProcess:
    """Run SQL as the table owner, who can only sign in inside the container."""

    command = (
        'PGPASSWORD="$(cat /run/db/owner-password)" '
        "psql -v ON_ERROR_STOP=1 -U medextract_owner -d medextract -Atc \"$1\""
    )
    return subprocess.run(
        ["docker", "exec", CONTAINER, "bash", "-c", command, "--", sql],
        capture_output=True, text=True, check=False,
    )  # fmt: skip


def _case(tmp_path: Path) -> tuple[str, Path]:
    case_id = f"case-{uuid.uuid4().hex[:12]}"
    pdf = tmp_path / f"{case_id}.pdf"
    write_mini_pdf(pdf)
    outputs = tmp_path / "outputs"
    write_outputs(extract_pdf(pdf, provider="offline", case_id=case_id), outputs)
    return case_id, outputs


def test_connections_are_encrypted_or_refused():
    import psycopg

    with psycopg.connect(URL, password=_password()) as connection:
        version, cipher = connection.execute(
            "SELECT version, cipher FROM pg_stat_ssl WHERE pid = pg_backend_pid()"
        ).fetchone()
        assert version == "TLSv1.3", cipher
        assert connection.execute("SHOW password_encryption").fetchone()[0] == "scram-sha-256"

    plain = URL.replace("sslmode=verify-full", "sslmode=disable")
    assert plain != URL
    with pytest.raises(psycopg.OperationalError, match="no encryption|pg_hba"):
        psycopg.connect(plain, password=_password(), connect_timeout=5)
    with pytest.raises(psycopg.OperationalError, match="password"):
        psycopg.connect(URL, password="wrong-password", connect_timeout=5)


def test_a_database_that_cannot_prove_who_it_is_is_refused(tmp_path):
    import psycopg

    from medextract.bootstrap import bootstrap

    # A certificate authority that did not sign this database's certificate.
    bootstrap(tmp_path, public_names=["localhost"])
    other_ca = tmp_path / "app" / "ca.crt"
    current = URL.split("sslrootcert=")[1].split("&")[0]
    with pytest.raises(psycopg.OperationalError, match="certificate"):
        psycopg.connect(URL.replace(current, str(other_ca)), password=_password())


def test_the_app_account_can_do_its_job_and_nothing_else():
    import psycopg

    refused = [
        "UPDATE event_log SET payload = ''",
        "DELETE FROM event_log",
        "TRUNCATE event_log",
        "DROP TABLE event_log",
        "ALTER TABLE event_log DISABLE TRIGGER USER",
        "CREATE TABLE scratch (id int)",
        "SELECT rolpassword FROM pg_authid",
        "COPY event_log TO PROGRAM 'cat'",
        "CREATE ROLE intruder LOGIN",
    ]
    for sql in refused:
        with psycopg.connect(URL, password=_password()) as connection:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                connection.execute(sql)
    roles = _raw(
        "SELECT rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls "
        "FROM pg_roles WHERE rolname = current_user"
    )
    assert roles == [(False, False, False, False, False)]
    # The owner role has no way in from the network at all.
    with pytest.raises(psycopg.OperationalError, match="pg_hba"):
        psycopg.connect(URL.replace("medextract_app@", "medextract_owner@"), password="x")


def test_review_edits_are_stored_encrypted_and_read_back(database, tmp_path):
    case_id, outputs = _case(tmp_path)
    extraction, _ = load_for_review(case_id, outputs=outputs)
    medication = extraction.medications[0]

    updated, event = apply_decision(
        case_id, medication_id=medication.id, field="dose", action="edit",
        value="20 mg", page=1, reviewer="Noor Nurse", outputs=outputs,
    )  # fmt: skip
    assert updated.medications[0].dose.normalized == "20 mg"
    route_case(case_id, status="ready", note="Dose confirmed by phone", reviewer="Avery",
               outputs=outputs)  # fmt: skip

    # Read back through the app: the edit, the route and the log are there.
    again, stale = load_for_review(case_id, outputs=outputs)
    assert again.medications[0].dose.normalized == "20 mg" and not stale
    assert read_route(case_id)["note"] == "Dose confirmed by phone"
    actions = [item.action for item in read_audit(case_id)]
    assert actions == ["edit", "route"]
    assert read_audit(f"{case_id}-other") == []

    # Nothing was written to the review folder.
    assert not (tmp_path / "unused-review-folder").exists()

    # Read straight from the database: only ciphertext and keyed hashes.
    ref = KeyRing.from_file(Path(os.environ["MEDEXTRACT_TEST_DATA_KEY_FILE"])).lookup(case_id)
    state = _raw("SELECT kind, payload FROM review_state WHERE case_ref = %s", (ref,))
    events = _raw("SELECT payload FROM event_log WHERE case_ref = %s", (ref,))
    assert {kind for kind, _ in state} == {"review", "route"} and len(events) == 2
    stored = b"".join(bytes(payload) for _, payload in state)
    stored += b"".join(bytes(row[0]) for row in events)
    for secret in (b"Lisinopril", b"20 mg", b"Elena", b"Noor", b"Dose confirmed", case_id.encode()):
        assert secret not in stored
    everything = _raw("SELECT encode(case_ref, 'escape') FROM review_state")
    assert all(case_id not in str(row[0]) for row in everything)


def test_reset_removes_the_working_copy_and_keeps_the_log(database, tmp_path):
    from medextract.review import reset_review

    case_id, outputs = _case(tmp_path)
    medication = load_for_review(case_id, outputs=outputs)[0].medications[0]
    apply_decision(
        case_id, medication_id=medication.id, field="dose", action="edit",
        value="40 mg", page=1, reviewer="nurse", outputs=outputs,
    )  # fmt: skip
    reset = reset_review(case_id, reviewer="nurse", outputs=outputs)
    assert reset.medications[0].dose.normalized == "10 mg"
    assert [item.action for item in read_audit(case_id)] == ["edit", "reset"]


def test_the_review_screen_works_on_the_database(database, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from medextract.api import create_app

    _client(tmp_path, user=None)  # writes the mini case and its outputs
    monkeypatch.setenv("MEDEXTRACT_OUTPUT", str(tmp_path / "outputs"))
    app = create_app(
        root=tmp_path, outputs=tmp_path / "outputs",
        samples=tmp_path / "samples", inbox=tmp_path / "inbox",
    )  # fmt: skip
    marker = f"probe-{uuid.uuid4().hex[:8]}"
    nurse = sign_in(TestClient(app), "nurse")
    case = nurse.get("/api/cases/mini-case").json()
    medication_id = case["extraction"]["medications"][0]["id"]
    saved = nurse.post(
        "/api/cases/mini-case/decisions",
        json={"medication_id": medication_id, "field": "prescriber", "action": "edit",
              "value": f"Dr. {marker}", "page": 1},
    )  # fmt: skip
    assert saved.status_code == 200, saved.text
    case = nurse.get("/api/cases/mini-case").json()
    assert marker in json.dumps(case["extraction"])
    assert case["audit"][-1]["new_value"] == f"Dr. {marker}"

    admin = sign_in(TestClient(app), "admin")
    entries = admin.get("/api/access-log").json()["entries"]
    assert any(item["action"] == "login" and item["user"] == "nurse" for item in entries)
    assert not (tmp_path / "unused-review-folder").exists()
    assert not _raw("SELECT 1 FROM event_log WHERE position(%s::bytea in payload) > 0",
                    (marker.encode(),))  # fmt: skip
    nurse.post("/api/cases/mini-case/reset")


def test_many_writers_leave_one_unbroken_chain(database, tmp_path):
    tag = uuid.uuid4().hex[:8]
    errors: list[Exception] = []

    def writer(number: int) -> None:
        try:
            for step in range(15):
                log_access(None, action="case_view", username=f"user-{tag}-{number}",
                           role="clinician", case_id=f"case-{tag}", page=step)  # fmt: skip
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=writer, args=(number,)) for number in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors
    mine = [item for item in read_access_log(limit=2000) if tag in (item["user"] or "")]
    assert len(mine) == 8 * 15
    for stream in ("audit", "access"):
        count, problems = database.verify(stream)
        assert count > 0 and problems == []


@pytest.mark.skipif(not CONTAINER, reason="needs the database container's name")
def test_zz_a_changed_or_removed_log_entry_is_found(database, tmp_path):
    """Runs last: it damages the log on purpose, as someone with full control
    of the database could, and checks that the damage is reported."""

    for step in range(4):
        log_access(None, action="case_view", username="reviewer", role="clinician", page=step)
    assert database.verify("access")[1] == []

    assert _as_owner("DELETE FROM event_log WHERE stream = 'access'").returncode != 0, (
        "even the owner is stopped by the append-only trigger"
    )

    ids = [row[0] for row in _raw("SELECT id FROM event_log WHERE stream='access' ORDER BY id")]
    removed, altered = ids[-3], ids[-1]
    done = _as_owner(
        "ALTER TABLE event_log DISABLE TRIGGER USER; "
        f"DELETE FROM event_log WHERE id = {removed}; "
        f"UPDATE event_log SET payload = (SELECT payload FROM event_log WHERE id = {ids[0]}) "
        f"WHERE id = {altered}; "
        "ALTER TABLE event_log ENABLE TRIGGER USER;"
    )
    assert done.returncode == 0, done.stderr
    _, problems = database.verify("access")
    text = "\n".join(problems)
    assert f"entry {ids[-2]}: an entry before it is missing or changed" in text
    assert f"entry {altered}: its chain value does not match" in text
