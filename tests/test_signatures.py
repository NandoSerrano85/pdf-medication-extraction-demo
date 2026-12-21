"""Every confirmation and change is signed: who, under which role, when, and what."""

import json

from medextract.cli import main
from medextract.record import build_record, record_pdf
from medextract.review import audit_path, change_log, read_audit
from medextract.signing import (
    ALTERED,
    BROKEN_CHAIN,
    OTHER_KEY,
    UNSIGNED,
    VALID,
    check_events,
    signing_key,
)
from test_api_and_llm import _client, sign_in


def _decide(client, medication_id, field, action, value=None):
    response = client.post(
        "/api/cases/mini-case/decisions",
        json={"medication_id": medication_id, "field": field, "action": action, "value": value},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _med(client):
    return client.get("/api/cases/mini-case").json()["extraction"]["medications"][0]["id"]


def _lines(tmp_path):
    path = audit_path(tmp_path / "review")
    return path, path.read_text(encoding="utf-8").splitlines()


def _statuses(tmp_path):
    reviews = tmp_path / "review"
    events = read_audit("mini-case", reviews=reviews, limit=1000)
    return check_events(events, key=signing_key(reviews))


def test_each_decision_is_signed_with_name_role_and_time(tmp_path):
    client = _client(tmp_path)
    med = _med(client)
    confirmed = _decide(client, med, "medication_name", "approve")
    changed = _decide(client, med, "dose", "edit", "20 mg")

    first, second = changed["audit"]
    assert confirmed["event"]["id"] == first["id"]
    for entry in (first, second):
        assert entry["reviewer"] == "nurse"
        assert entry["signer_name"] == "Noor Nurse"
        assert entry["signer_role"] == "clinician"
        assert entry["ts"]
        assert len(entry["signature"]) == 64
        assert entry["signature_status"] == VALID
        assert entry["signature_code"] == "-".join(
            entry["signature"][i : i + 4].upper() for i in (0, 4, 8)
        )
    # Each entry is tied to the one before it on the same case.
    assert first["signature_prev"] == ""
    assert second["signature_prev"] == first["signature"]
    assert changed["signatures"] == {
        "entries": 2, "signed": 2, "unsigned": 0, "valid": 2, "unchecked": 0,
        "problems": 0, "ok": True,
    }  # fmt: skip


def test_a_request_cannot_choose_the_signer(tmp_path):
    client = _client(tmp_path)
    response = client.post(
        "/api/cases/mini-case/decisions",
        json={
            "medication_id": _med(client),
            "field": "dose",
            "action": "approve",
            "signer_name": "Someone Else",
        },
    )
    assert response.status_code == 200
    assert response.json()["event"]["signer_name"] == "Noor Nurse"


def test_routing_checks_and_starting_over_are_signed_too(tmp_path):
    client = _client(tmp_path)
    _decide(client, _med(client), "dose", "approve")
    assert client.post("/api/cases/mini-case/reset").status_code == 200
    sign_in(client, "adjuster")
    routed = client.post(
        "/api/cases/mini-case/route", json={"status": "clinical_review", "note": "Please check"}
    )
    assert routed.status_code == 200, routed.text
    log = routed.json()["audit"]
    assert [entry["action"] for entry in log] == ["approve", "reset", "route"]
    assert [entry["signer_role"] for entry in log] == ["clinician", "clinician", "adjuster"]
    assert log[-1]["signer_name"] == "Avery Adjuster"
    assert all(entry["signature_status"] == VALID for entry in log)


def test_an_edited_entry_fails_its_signature(tmp_path):
    client = _client(tmp_path)
    med = _med(client)
    _decide(client, med, "dose", "edit", "20 mg")
    _decide(client, med, "frequency", "approve")
    path, lines = _lines(tmp_path)
    forged = json.loads(lines[0])
    forged["new_value"] = "200 mg"
    path.write_text("\n".join([json.dumps(forged), lines[1]]) + "\n", encoding="utf-8")

    assert _statuses(tmp_path) == [ALTERED, VALID]
    view = client.get("/api/cases/mini-case").json()
    assert view["signatures"]["problems"] == 1
    assert view["signatures"]["ok"] is False
    assert "changed after it was signed" in view["audit"][0]["signature_note"]


def test_changing_who_signed_fails_the_signature(tmp_path):
    client = _client(tmp_path)
    _decide(client, _med(client), "dose", "approve")
    path, lines = _lines(tmp_path)
    for field, value in (("reviewer", "admin"), ("signer_role", "admin"), ("ts", "2020-01-01")):
        forged = json.loads(lines[0])
        forged[field] = value
        path.write_text(json.dumps(forged) + "\n", encoding="utf-8")
        assert _statuses(tmp_path) == [ALTERED], field


def test_a_removed_entry_shows_on_the_one_after_it(tmp_path):
    client = _client(tmp_path)
    med = _med(client)
    for field in ("medication_name", "dose", "frequency"):
        _decide(client, med, field, "approve")
    path, lines = _lines(tmp_path)
    path.write_text("\n".join([lines[0], lines[2]]) + "\n", encoding="utf-8")
    assert _statuses(tmp_path) == [VALID, BROKEN_CHAIN]


def test_entries_from_before_signatures_still_load(tmp_path):
    client = _client(tmp_path)
    old = {
        "id": "old-1", "ts": "2026-12-01T10:00:00+00:00", "reviewer": "nurse",
        "case_id": "mini-case", "medication_id": None, "field": None, "action": "reset",
    }  # fmt: skip
    path = audit_path(tmp_path / "review")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(old) + "\n", encoding="utf-8")
    view = _decide(client, _med(client), "dose", "approve")
    assert [entry["signature_status"] for entry in view["audit"]] == [UNSIGNED, VALID]
    assert view["signatures"]["ok"] is True
    assert view["signatures"]["unsigned"] == 1


def test_a_different_key_is_not_reported_as_tampering(tmp_path, monkeypatch):
    client = _client(tmp_path)
    _decide(client, _med(client), "dose", "approve")
    monkeypatch.setenv("MEDEXTRACT_SECRET", "another-secret-of-at-least-32-characters")
    assert _statuses(tmp_path) == [OTHER_KEY]
    counts = change_log("mini-case", reviews=tmp_path / "review")["signatures"]
    assert (counts["problems"], counts["unchecked"], counts["ok"]) == (0, 1, False)


def test_the_key_comes_from_the_secret_or_a_kept_file(tmp_path, monkeypatch):
    monkeypatch.delenv("MEDEXTRACT_SECRET", raising=False)
    monkeypatch.delenv("MEDEXTRACT_SECRET_FILE", raising=False)
    monkeypatch.delenv("MEDEXTRACT_DATA_KEY_FILE", raising=False)
    reviews = tmp_path / "review"
    first = signing_key(reviews)
    assert signing_key(reviews) == first
    assert (reviews / "signing.key").stat().st_mode & 0o077 == 0
    monkeypatch.setenv("MEDEXTRACT_SECRET", "a-configured-secret-of-32-characters!")
    configured = signing_key(reviews)
    assert configured != first
    assert configured == signing_key(tmp_path / "elsewhere")
    assert not (tmp_path / "elsewhere").exists()


def test_with_a_data_key_no_signing_key_is_written_to_disk(tmp_path, monkeypatch):
    import secrets

    from medextract.crypto import KEY_FILE_ENV, KeyRing, format_key_line

    key_file = tmp_path / "data.key"
    older = format_key_line("k1", secrets.token_bytes(32), locked=False)
    key_file.write_text(older + "\n", encoding="utf-8")
    monkeypatch.setenv(KEY_FILE_ENV, str(key_file))
    reviews = tmp_path / "review"
    first = signing_key(reviews)
    assert first == KeyRing.from_file(key_file).signing_key()
    assert not reviews.exists()
    # A new data key for new values leaves old signatures checkable.
    newer = format_key_line("k2", secrets.token_bytes(32), locked=False)
    key_file.write_text(newer + "\n" + older + "\n", encoding="utf-8")
    assert signing_key(reviews) == first


def test_the_review_record_carries_the_signatures(tmp_path):
    client = _client(tmp_path)
    _decide(client, _med(client), "dose", "edit", "20 mg")
    record = build_record("mini-case", outputs=tmp_path / "outputs", reviews=tmp_path / "review")
    line = record["log"][0]
    assert (line["by"], line["by_name"], line["role"]) == ("nurse", "Noor Nurse", "clinician")
    assert line["signature_status"] == VALID
    assert len(line["signature"]) == 14
    assert record["signatures"]["valid"] == 1
    assert record_pdf(record).startswith(b"%PDF")


def test_the_command_checks_every_case_and_fails_on_tampering(tmp_path, monkeypatch, capsys):
    client = _client(tmp_path)
    _decide(client, _med(client), "dose", "edit", "20 mg")
    monkeypatch.setenv("MEDEXTRACT_REVIEW", str(tmp_path / "review"))
    assert main(["verify-signatures"]) == 0
    assert "mini-case: 1 entries, 1 signatures check out" in capsys.readouterr().out

    path, lines = _lines(tmp_path)
    path.write_text(lines[0].replace("20 mg", "25 mg") + "\n", encoding="utf-8")
    assert main(["verify-signatures"]) == 1
    assert "changed after it was signed" in capsys.readouterr().out
