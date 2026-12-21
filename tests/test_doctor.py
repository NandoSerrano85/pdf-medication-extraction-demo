"""The doctor role: sign-off, clearing warnings, and their own prescriptions."""

import json

from fastapi.testclient import TestClient

from medextract.api import create_app
from medextract.auth import PERMISSIONS, UserStore
from medextract.physician import prescriber_match
from medextract.record import build_record
from test_api_and_llm import _client, sign_in

URL = "/api/cases/mini-case"


def _as(client: TestClient, username: str) -> TestClient:
    """A second browser on the same server, signed in as someone else."""

    return sign_in(TestClient(client.app), username)


def _med(client: TestClient) -> dict:
    return client.get(URL).json()["extraction"]["medications"][0]


def _confirm_all(client: TestClient) -> None:
    med = _med(client)
    for field in ("medication_name", "dose", "frequency", "start_date", "prescriber"):
        if med[field]["review_required"]:
            saved = client.post(
                f"{URL}/decisions",
                json={"medication_id": med["id"], "field": field, "action": "approve"},
            )
            assert saved.status_code == 200, saved.text


def test_doctor_can_do_what_a_clinician_can_and_more():
    assert PERMISSIONS["clinician"] < PERMISSIONS["doctor"]
    assert {"sign_off", "clear_warning", "own_prescriptions"} <= PERMISSIONS["doctor"]
    for role in ("clinician", "adjuster", "admin"):
        assert not PERMISSIONS[role] & {"sign_off", "clear_warning", "own_prescriptions"}


def test_demo_doctor_account_signs_in_with_its_names():
    doctor = UserStore().authenticate("doctor", "doctor-demo")
    assert doctor.role == "doctor"
    assert doctor.prescriber_names == ("Dr. Luis Ortega",)
    # Another role never carries prescriber names.
    assert UserStore().get("nurse").prescriber_names == ()


def test_prescriber_names_are_matched_by_family_and_given_name():
    names = ("Dr. Elena Cho",)
    assert prescriber_match("Elena Cho, MD", names) == "full"
    assert prescriber_match("Dr. E. Cho", names) == "full"
    assert prescriber_match("Dr. Cho", names) == "family"
    assert prescriber_match("Dr. Elena Park", names) is None
    assert prescriber_match("Dr. Anil Cho", names) is None
    assert prescriber_match(None, names) is None
    assert prescriber_match("Dr. Elena Cho", ()) is None


def test_only_a_doctor_signs_off_and_the_log_names_them(tmp_path):
    nurse = _client(tmp_path)
    _confirm_all(nurse)
    refused = nurse.post(f"{URL}/sign-off", json={"action": "sign"})
    assert refused.status_code == 403
    adjuster = _as(nurse, "adjuster")
    assert adjuster.post(f"{URL}/sign-off", json={"action": "sign"}).status_code == 403

    doctor = _as(nurse, "doctor")
    signed = doctor.post(f"{URL}/sign-off", json={"action": "sign", "note": "Reviewed."})
    assert signed.status_code == 200, signed.text
    state = signed.json()["sign_off"]
    assert state["signed"] and not state["stale"]
    assert (state["by"], state["name"], state["note"]) == ("doctor", "Dr. Luis Ortega", "Reviewed.")
    event = signed.json()["audit"][-1]
    assert (event["action"], event["reviewer"]) == ("sign_off", "doctor")
    assert event["signer_name"] == "Dr. Luis Ortega"
    assert event["signer_role"] == "doctor" and event["signature_status"] == "valid"
    # Signing twice is refused, and everyone sees the sign-off.
    assert doctor.post(f"{URL}/sign-off", json={"action": "sign"}).status_code == 409
    assert nurse.get(URL).json()["sign_off"]["signed"]


def test_sign_off_waits_for_values_that_need_review(tmp_path, sample_extractions):
    _by_id, destination = sample_extractions
    doctor = _sample_client(tmp_path, destination, "doctor")
    url = "/api/cases/history-moreno-back"
    state = doctor.get(url).json()["sign_off"]
    assert state["waiting"] > 0 and not state["can_sign"]
    refused = doctor.post(f"{url}/sign-off", json={"action": "sign"})
    assert refused.status_code == 409
    assert "wait for review" in refused.json()["detail"]


def test_a_later_change_makes_the_sign_off_out_of_date(tmp_path):
    nurse = _client(tmp_path)
    _confirm_all(nurse)
    doctor = _as(nurse, "doctor")
    assert doctor.post(f"{URL}/sign-off", json={"action": "sign"}).status_code == 200
    med = _med(nurse)
    changed = nurse.post(
        f"{URL}/decisions",
        json={"medication_id": med["id"], "field": "dose", "action": "edit", "value": "20 mg"},
    )
    state = changed.json()["sign_off"]
    assert not state["signed"] and state["stale"] and state["changes_since"] == 1
    assert state["name"] == "Dr. Luis Ortega"
    # The doctor signs the list as it now reads.
    again = doctor.post(f"{URL}/sign-off", json={"action": "sign"})
    assert again.json()["sign_off"]["signed"]
    withdrawn = doctor.post(f"{URL}/sign-off", json={"action": "withdraw"})
    assert not withdrawn.json()["sign_off"]["signed"] and not withdrawn.json()["sign_off"]["stale"]
    assert doctor.post(f"{URL}/sign-off", json={"action": "withdraw"}).status_code == 409


def test_the_review_record_carries_the_sign_off(tmp_path):
    nurse = _client(tmp_path)
    _confirm_all(nurse)
    record = build_record(
        "mini-case", outputs=tmp_path / "outputs", reviews=tmp_path / "review"
    )
    assert not record["sign_off"]["signed"]
    _as(nurse, "doctor").post(f"{URL}/sign-off", json={"action": "sign"})
    record = build_record(
        "mini-case", outputs=tmp_path / "outputs", reviews=tmp_path / "review"
    )
    assert record["sign_off"]["signed"] and record["sign_off"]["name"] == "Dr. Luis Ortega"
    assert record["log"][-1]["action_label"] == "signed off the medication list"
    assert nurse.get(f"{URL}/record.pdf").content.startswith(b"%PDF")


def _sample_client(tmp_path, destination, user):
    app = create_app(root=tmp_path, outputs=destination, reviews=tmp_path / "review")
    return sign_in(TestClient(app), user)


def _warnings(case: dict) -> list[dict]:
    return [
        *(check for drug in case["history"]["drugs"] for check in drug["checks"]),
        *case["opioids"]["checks"],
    ]


def test_a_nurse_checks_a_warning_but_only_a_doctor_clears_it(tmp_path, sample_extractions):
    _by_id, destination = sample_extractions
    url = "/api/cases/history-moreno-back"
    nurse = _sample_client(tmp_path, destination, "nurse")
    case = nurse.get(url).json()
    warnings = _warnings(case)
    assert case["opioids"]["checks"] and case["history"]["open_checks"]
    opioid_key = case["opioids"]["checks"][0]["key"]
    before = case["sign_off"]["open_warnings"]
    assert before == len(warnings)

    # The nurse may record a check. That does not clear the warning.
    checked = nurse.post(f"{url}/checks", json={"key": opioid_key, "action": "confirm"}).json()
    mark = next(item for item in checked["opioids"]["checks"] if item["key"] == opioid_key)
    assert mark["settled"] and not mark["cleared"]
    assert checked["sign_off"]["open_warnings"] == before
    assert checked["opioids"]["awaiting_doctor"] == len(case["opioids"]["checks"])
    body = {"key": opioid_key, "action": "clear", "reason": "Short taper, reviewed with patient."}
    assert nurse.post(f"{url}/warnings", json=body).status_code == 403

    doctor = _as(nurse, "doctor")
    assert (
        doctor.post(f"{url}/warnings", json={**body, "reason": " "}).status_code == 422
    )
    cleared = doctor.post(f"{url}/warnings", json=body)
    assert cleared.status_code == 200, cleared.text
    mark = next(item for item in cleared.json()["opioids"]["checks"] if item["key"] == opioid_key)
    assert mark["cleared"] and mark["settled"]
    assert mark["cleared_by"] == "Dr. Luis Ortega"
    assert mark["cleared_reason"] == "Short taper, reviewed with patient."
    assert cleared.json()["sign_off"]["open_warnings"] == before - 1
    event = cleared.json()["event"]
    assert (event["action"], event["note"]) == ("clear_warning", body["reason"])
    assert doctor.post(f"{url}/warnings", json=body).status_code == 409

    # The nurse cannot undo the doctor's call, by either button.
    undo = nurse.post(f"{url}/checks", json={"key": opioid_key, "action": "reopen"})
    assert undo.status_code == 409
    again = nurse.post(f"{url}/checks", json={"key": opioid_key, "action": "confirm"})
    assert again.status_code == 409
    restored = doctor.post(f"{url}/warnings", json={"key": opioid_key, "action": "restore"})
    mark = next(item for item in restored.json()["opioids"]["checks"] if item["key"] == opioid_key)
    assert not mark["cleared"] and not mark["settled"]

    # A medication history warning clears the same way. A packet check does not.
    history_key = next(
        check["key"] for drug in case["history"]["drugs"] for check in drug["checks"]
    )
    done = doctor.post(
        f"{url}/warnings", json={"key": history_key, "action": "clear", "reason": "Confirmed."}
    )
    assert done.status_code == 200
    assert done.json()["history"]["awaiting_doctor"] == case["history"]["awaiting_doctor"] - 1
    unknown = doctor.post(
        f"{url}/warnings", json={"key": "0" * 16, "action": "clear", "reason": "Confirmed."}
    )
    assert unknown.status_code == 409


def test_a_doctor_sees_and_answers_for_their_own_prescriptions(tmp_path, sample_extractions):
    _by_id, destination = sample_extractions
    doctor = _sample_client(tmp_path, destination, "doctor")
    listed = doctor.get("/api/my-prescriptions").json()
    rows = listed["prescriptions"]
    assert listed["names"] == ["Dr. Luis Ortega"]
    assert rows and listed["open"] == len(rows)
    assert {row["prescriber"] for row in rows} == {"Dr. Luis Ortega"}
    assert {row["case_id"] for row in rows} == {"case-okonkwo-dm", "messy-park-sig"}
    nurse = _as(doctor, "nurse")
    assert nurse.get("/api/my-prescriptions").status_code == 403

    first, second = rows[0], rows[1]
    url = f"/api/cases/{first['case_id']}"
    yes = doctor.post(
        f"{url}/prescriptions", json={"medication_id": first["medication_id"], "action": "confirm"}
    )
    assert yes.status_code == 200, yes.text
    url2 = f"/api/cases/{second['case_id']}"
    no_reason = doctor.post(
        f"{url2}/prescriptions",
        json={"medication_id": second["medication_id"], "action": "dispute"},
    )
    assert no_reason.status_code == 422
    no = doctor.post(
        f"{url2}/prescriptions",
        json={
            "medication_id": second["medication_id"],
            "action": "dispute",
            "note": "I did not write this order.",
        },
    )
    assert no.status_code == 200, no.text
    listed = doctor.get("/api/my-prescriptions").json()
    standing = {row["medication_id"]: row["standing"] for row in listed["prescriptions"]}
    assert standing[first["medication_id"]] == "confirmed"
    assert standing[second["medication_id"]] == "disputed"
    assert listed["open"] == len(rows) - 2

    # Everyone on the case sees the dispute, and the record lists it as open.
    seen = next(
        item
        for item in nurse.get(url2).json()["prescriptions"]
        if item["medication_id"] == second["medication_id"]
    )
    assert seen["standing"] == "disputed" and not seen["mine"]
    assert seen["note"] == "I did not write this order."
    record = build_record(second["case_id"], outputs=destination, reviews=tmp_path / "review")
    assert any(item["kind"] == "Prescriber's answer" for item in record["open_items"])

    # A correction to the order reopens the doctor's answer.
    nurse.post(
        f"{url}/decisions",
        json={
            "medication_id": first["medication_id"],
            "field": "dose",
            "action": "edit",
            "value": "999 mg",
        },
    )
    listed = doctor.get("/api/my-prescriptions").json()
    standing = {row["medication_id"]: row["standing"] for row in listed["prescriptions"]}
    assert standing[first["medication_id"]] == "open"


def test_a_doctor_cannot_answer_for_another_doctors_order(tmp_path):
    # The mini case is written by Dr. Elena Cho, not the demo doctor.
    nurse = _client(tmp_path)
    doctor = _as(nurse, "doctor")
    med = _med(doctor)
    refused = doctor.post(
        f"{URL}/prescriptions", json={"medication_id": med["id"], "action": "confirm"}
    )
    assert refused.status_code == 403
    assert doctor.get("/api/my-prescriptions").json()["prescriptions"] == []
    assert doctor.get(URL).json()["prescriptions"] == []
    log = [
        json.loads(line)
        for line in (tmp_path / "review" / "access.jsonl").read_text().splitlines()
    ]
    assert any(e["action"] == "denied" and e["detail"] == "not the prescriber" for e in log)


def test_a_doctors_reason_is_part_of_what_is_signed(tmp_path, sample_extractions):
    from medextract.review import read_audit
    from medextract.signing import ALTERED, VALID, check_events, signing_key

    _by_id, destination = sample_extractions
    url = "/api/cases/history-moreno-back"
    doctor = _sample_client(tmp_path, destination, "doctor")
    key = doctor.get(url).json()["opioids"]["checks"][0]["key"]
    cleared = doctor.post(
        f"{url}/warnings", json={"key": key, "action": "clear", "reason": "Planned taper."}
    )
    event = cleared.json()["event"]
    assert event["signature"] and event["signer_name"] == "Dr. Luis Ortega"
    reviews = tmp_path / "review"
    events = read_audit("history-moreno-back", reviews=reviews, limit=100)
    secret = signing_key(reviews)
    assert check_events(events, key=secret) == [VALID]
    # Rewriting the reason afterwards breaks the signature.
    forged = [events[0].model_copy(update={"note": "No reason needed."})]
    assert check_events(forged, key=secret) == [ALTERED]
