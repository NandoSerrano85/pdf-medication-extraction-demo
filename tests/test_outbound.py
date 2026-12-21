"""Sending a case outward: off by default, only what is ready, a signed log
entry for every try, and a retry that never makes a second copy."""

import importlib.util
import json
from pathlib import Path

import pytest

from medextract import outbound
from medextract.outbound import build_bundle, destination, packet_for
from medextract.signing import check_events, signing_key
from test_api_and_llm import _client, sign_in
from test_handoff import _flag_start_date

_SPEC = importlib.util.spec_from_file_location(
    "test_receiver", Path(__file__).resolve().parents[1] / "scripts" / "test_receiver.py"
)
receiver_module = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(receiver_module)

_NAMES = ("RECORDS", "PHARMACY", "INSURANCE")


@pytest.fixture(autouse=True)
def _no_destinations(monkeypatch):
    for name in _NAMES:
        monkeypatch.delenv(f"MEDEXTRACT_SEND_{name}_URL", raising=False)
        monkeypatch.delenv(f"MEDEXTRACT_SEND_{name}_TOKEN", raising=False)
    monkeypatch.setattr(outbound.time, "sleep", lambda _seconds: None)


@pytest.fixture
def receiver():
    """The stand-in records system, listening on this machine only."""

    started = []

    def make(**options):
        box = receiver_module.Receiver(**options)
        server = receiver_module.start(box)
        started.append(server)
        return box, f"http://127.0.0.1:{server.server_address[1]}/fhir"

    yield make
    for server in started:
        server.shutdown()


def _to(case: dict, recipient: str) -> dict:
    return next(item for item in case["outbound"]["destinations"] if item["id"] == recipient)


def test_sending_is_off_until_an_address_is_set(tmp_path):
    client = _client(tmp_path, "doctor")
    case = client.get("/api/cases/mini-case").json()
    assert case["outbound"]["on"] is False
    for item in case["outbound"]["destinations"]:
        assert item["on"] is False and item["can_send"] is False
        assert "turned off" in item["why_not"]
    refused = client.post("/api/cases/mini-case/send/pharmacy")
    assert refused.status_code == 409
    assert "turned off" in refused.json()["detail"]
    # Nothing was tried, so nothing is in the change log.
    assert not client.get("/api/cases/mini-case").json()["audit"]


def test_an_address_must_be_https_unless_it_is_this_machine(monkeypatch):
    monkeypatch.setenv("MEDEXTRACT_SEND_RECORDS_URL", "http://records.example.org/fhir")
    assert destination("records") == (None, outbound.destination("records")[1])
    assert "https://" in destination("records")[1]
    monkeypatch.setenv("MEDEXTRACT_SEND_RECORDS_URL", "https://user:secret@records.example.org")
    assert destination("records")[0] is None
    monkeypatch.setenv("MEDEXTRACT_SEND_RECORDS_URL", "https://records.example.org/fhir")
    assert destination("records")[0].host == "records.example.org"
    monkeypatch.setenv("MEDEXTRACT_SEND_RECORDS_URL", "http://127.0.0.1:8765/fhir")
    assert destination("records")[0].host == "127.0.0.1:8765"


def test_a_send_reaches_the_receiver_and_is_signed_in_the_change_log(
    tmp_path, monkeypatch, receiver
):
    box, url = receiver(token="practice-token")
    monkeypatch.setenv("MEDEXTRACT_SEND_RECORDS_URL", url)
    monkeypatch.setenv("MEDEXTRACT_SEND_RECORDS_TOKEN", "practice-token")
    client = _client(tmp_path)

    case = client.get("/api/cases/mini-case").json()
    assert _to(case, "records")["can_send"] is True
    assert _to(case, "pharmacy")["on"] is False

    sent = client.post("/api/cases/mini-case/send/records")
    assert sent.status_code == 200, sent.text
    case = sent.json()
    assert box.counts() == {
        "Claim": 0, "MedicationRequest": 0, "MedicationStatement": 1, "Patient": 1,
    }  # fmt: skip
    stored = next(iter(box.stored["MedicationStatement"].values()))
    assert stored["medicationCodeableConcept"]["text"]
    assert stored["dosage"][0]["text"].startswith("10 mg")
    assert stored["meta"]["tag"][0]["code"] == "HTEST"

    row = _to(case, "records")
    assert row["last"]["status"] == "sent" and row["up_to_date"] is True
    assert row["last"]["by"] == "Noor Nurse"
    entry = case["audit"][-1]
    assert entry["action"] == "send"
    assert entry["new_value"].startswith("1 medication to 127.0.0.1")
    assert entry["signature_status"] == "valid"
    # The token and the message itself are in no log.
    logs = "".join(path.read_text() for path in (tmp_path / "review").glob("*.jsonl"))
    assert "practice-token" not in logs and "medicationCodeableConcept" not in logs
    assert '"action": "send"' in logs  # the access log line


def test_sending_twice_makes_no_second_copy_and_a_correction_replaces(
    tmp_path, monkeypatch, receiver
):
    box, url = receiver()
    monkeypatch.setenv("MEDEXTRACT_SEND_RECORDS_URL", url)
    client = _client(tmp_path)
    assert client.post("/api/cases/mini-case/send/records").status_code == 200
    assert client.post("/api/cases/mini-case/send/records").status_code == 200
    assert box.counts()["MedicationStatement"] == 1 and box.counts()["Patient"] == 1

    med = client.get("/api/cases/mini-case").json()["extraction"]["medications"][0]
    changed = client.post(
        "/api/cases/mini-case/decisions",
        json={"medication_id": med["id"], "field": "dose", "action": "edit", "value": "20 mg"},
    )
    assert changed.status_code == 200, changed.text
    # The other side still has the old dose, and the screen says so.
    assert _to(changed.json(), "records")["up_to_date"] is False
    again = client.post("/api/cases/mini-case/send/records").json()
    assert _to(again, "records")["up_to_date"] is True
    stored = next(iter(box.stored["MedicationStatement"].values()))
    assert stored["dosage"][0]["text"].startswith("20 mg")
    assert box.counts()["MedicationStatement"] == 1


def test_a_failed_send_is_logged_and_can_be_tried_again(tmp_path, monkeypatch, receiver):
    # Two tries per press, so the first press fails twice.
    box, url = receiver(fail_first=2)
    monkeypatch.setenv("MEDEXTRACT_SEND_RECORDS_URL", url)
    client = _client(tmp_path)

    failed = client.post("/api/cases/mini-case/send/records")
    assert failed.status_code == 200
    row = _to(failed.json(), "records")["last"]
    assert row["status"] == "failed" and row["tries"] == 1
    assert "503" in row["detail"] and "Try again later" in row["detail"]
    assert failed.json()["audit"][-1]["action"] == "send_failed"
    assert box.counts()["MedicationStatement"] == 0

    retried = client.post(f"/api/cases/mini-case/sends/{row['id']}/retry")
    assert retried.status_code == 200, retried.text
    log = retried.json()["outbound"]["sends"]
    assert len(log) == 1 and log[0]["status"] == "sent" and log[0]["tries"] == 2
    assert box.counts()["MedicationStatement"] == 1
    # A message that went through cannot be "tried again".
    assert client.post(f"/api/cases/mini-case/sends/{row['id']}/retry").status_code == 409
    assert client.post("/api/cases/mini-case/sends/nope/retry").status_code == 409


def test_a_wrong_token_or_no_server_fails_in_plain_words(tmp_path, monkeypatch, receiver):
    _box, url = receiver(token="right")
    monkeypatch.setenv("MEDEXTRACT_SEND_RECORDS_URL", url)
    monkeypatch.setenv("MEDEXTRACT_SEND_RECORDS_TOKEN", "wrong")
    client = _client(tmp_path)
    row = _to(client.post("/api/cases/mini-case/send/records").json(), "records")["last"]
    assert row["status"] == "failed" and "did not accept the sign-in" in row["detail"]

    monkeypatch.setenv("MEDEXTRACT_SEND_RECORDS_URL", "http://127.0.0.1:9/fhir")
    row = _to(client.post("/api/cases/mini-case/send/records").json(), "records")["last"]
    assert row["status"] == "failed" and "Could not connect" in row["detail"]


def test_who_may_send_to_whom(tmp_path, monkeypatch, receiver):
    box, url = receiver()
    for name in _NAMES:
        monkeypatch.setenv(f"MEDEXTRACT_SEND_{name}_URL", url)
    client = _client(tmp_path)
    # A nurse does not send an order to a pharmacy. A doctor does.
    refused = client.post("/api/cases/mini-case/send/pharmacy")
    assert refused.status_code == 409 and "A doctor" in refused.json()["detail"]
    assert _to(client.get("/api/cases/mini-case").json(), "pharmacy")["can_send"] is False
    client.post("/api/logout")
    sign_in(client, "doctor")
    assert client.post("/api/cases/mini-case/send/pharmacy").status_code == 200
    assert box.counts()["MedicationRequest"] == 1
    # An admin reads and sends nothing; an adjuster sends to the insurer only.
    client.post("/api/logout")
    sign_in(client, "adjuster")
    assert client.post("/api/cases/mini-case/send/records").status_code == 409
    assert client.post("/api/cases/mini-case/send/insurance").status_code == 200
    client.post("/api/logout")
    sign_in(client, "admin")
    assert client.post("/api/cases/mini-case/send/insurance").status_code == 409
    assert client.post("/api/cases/mini-case/send/elsewhere").status_code == 404


def test_what_waits_for_review_is_not_sent(tmp_path, monkeypatch, receiver):
    box, url = receiver()
    monkeypatch.setenv("MEDEXTRACT_SEND_RECORDS_URL", url)
    client = _client(tmp_path)
    _flag_start_date(tmp_path)
    client.post("/api/cases/mini-case/reset")
    case = client.get("/api/cases/mini-case").json()
    row = _to(case, "records")
    assert row["ready"] == 0 and row["held"] == 1 and row["can_send"] is False
    refused = client.post("/api/cases/mini-case/send/records")
    assert refused.status_code == 409 and "No medication is ready" in refused.json()["detail"]
    assert box.posts == 0


def test_the_bundle_is_one_the_receiver_accepts_for_every_sample(sample_extractions):
    by_id, _destination = sample_extractions
    checked = 0
    for extraction in by_id.values():
        for recipient in outbound.DESTINATIONS:
            packet = packet_for(recipient, extraction)
            if not packet["ready"]:
                continue
            bundle = build_bundle(recipient, extraction, packet)
            assert receiver_module.problems(bundle) == [], (extraction.case_id, recipient)
            assert len(bundle["entry"]) == len(packet["ready"]) + 1
            # The same case gives the same message, so a retry is recognized.
            assert outbound.fingerprint(bundle) == outbound.fingerprint(
                build_bundle(recipient, extraction, packet)
            )
            # The pharmacy gets no record number, claim or page.
            if recipient == "pharmacy":
                text = json.dumps(bundle)
                assert "record-number" not in text and "Read from page" not in text
            checked += 1
    assert checked > 10


def test_a_prepared_prior_authorization_goes_with_the_insurance_list(
    tmp_path, monkeypatch, receiver
):
    box, url = receiver()
    monkeypatch.setenv("MEDEXTRACT_SEND_INSURANCE_URL", url)
    client = _client(tmp_path)
    case = client.get("/api/cases/mini-case").json()
    med = case["extraction"]["medications"][0]
    # The words on the request change once sending is set up.
    assert "Nothing is sent" not in case["prior_auth"]["note"]
    prepared = client.post(
        "/api/cases/mini-case/prior-auth",
        json={
            "medication_id": med["id"],
            "action": "prepare",
            "urgency": "urgent",
            "reason": "Blood pressure not controlled on the first medication.",
            "tried": "Hydrochlorothiazide for three months.",
            "diagnosis": "Hypertension",
            "quantity": "30 tablets",
        },
    )
    assert prepared.status_code == 200, prepared.text
    item = prepared.json()["prior_auth"]["items"][0]
    if not item.get("document"):
        pytest.skip("the mini case lacks what a request needs (insurer or member number)")
    assert _to(prepared.json(), "insurance")["requests"] == 1
    sent = client.post("/api/cases/mini-case/send/insurance").json()
    assert "1 prior authorization request" in sent["audit"][-1]["new_value"]
    claim = next(iter(box.stored["Claim"].values()))
    assert claim["use"] == "preauthorization"
    assert claim["priority"]["coding"][0]["code"] == "stat"
    assert any("Hydrochlorothiazide" in info["valueString"] for info in claim["supportingInfo"])


def test_send_entries_keep_the_signature_chain_whole(tmp_path, monkeypatch, receiver):
    from medextract.review import read_audit

    _box, url = receiver(fail_first=2)
    monkeypatch.setenv("MEDEXTRACT_SEND_RECORDS_URL", url)
    client = _client(tmp_path)
    client.post("/api/cases/mini-case/send/records")
    client.post("/api/cases/mini-case/send/records")
    events = read_audit("mini-case", reviews=tmp_path / "review")
    assert [event.action for event in events] == ["send_failed", "send"]
    assert check_events(events, key=signing_key(tmp_path / "review")) == ["valid", "valid"]
