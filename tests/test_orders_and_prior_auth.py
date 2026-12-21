"""Orders a doctor writes in the app, and prior authorization requests."""

from fastapi.testclient import TestClient

from medextract.auth import PERMISSIONS
from medextract.record import build_record, record_pdf
from test_api_and_llm import _client, sign_in

URL = "/api/cases/mini-case"
ORDER = {
    "medication_name": "Metformin",
    "dose": "500 mg",
    "frequency": "BID",
    "start_date": "2026-12-19",
}


def _as(client: TestClient, username: str) -> TestClient:
    return sign_in(TestClient(client.app), username)


def _write(doctor: TestClient, **changes) -> dict:
    saved = doctor.post(f"{URL}/orders", json={**ORDER, "confirm": True, **changes})
    assert saved.status_code == 200, saved.text
    assert saved.json()["saved"]
    return saved.json()


def _settle(client: TestClient) -> None:
    for med in client.get(URL).json()["extraction"]["medications"]:
        for field in ("medication_name", "dose", "frequency", "start_date", "prescriber"):
            if med[field]["review_required"]:
                saved = client.post(
                    f"{URL}/decisions",
                    json={"medication_id": med["id"], "field": field, "action": "approve"},
                )
                assert saved.status_code == 200, saved.text


REQUEST = {
    "action": "prepare",
    "urgency": "standard",
    "reason": "Blood sugar is not controlled on diet alone.",
    "tried": "Diet and exercise for three months.",
    "diagnosis": "Type 2 diabetes",
    "quantity": "60 tablets, 30 days",
}


def test_only_a_doctor_writes_an_order_and_nurses_and_doctors_prepare_requests():
    assert "write_order" in PERMISSIONS["doctor"]
    for role in ("clinician", "adjuster", "admin"):
        assert "write_order" not in PERMISSIONS[role]
    assert "prior_auth" in PERMISSIONS["clinician"] and "prior_auth" in PERMISSIONS["doctor"]
    assert "prior_auth" not in PERMISSIONS["adjuster"] | PERMISSIONS["admin"]


def test_a_doctor_writes_an_order_and_it_joins_the_packet(tmp_path):
    nurse = _client(tmp_path)
    before = nurse.get(URL).json()
    assert nurse.post(f"{URL}/orders", json=ORDER).status_code == 403
    assert _as(nurse, "adjuster").post(f"{URL}/orders", json=ORDER).status_code == 403

    doctor = _as(nurse, "doctor")
    body = _write(doctor)
    meds = body["extraction"]["medications"]
    assert len(meds) == len(before["extraction"]["medications"]) + 1
    order = meds[-1]
    assert order["id"] == body["medication_id"] and order["id"].startswith("order-")
    assert order["medication_name"]["normalized"] == "metformin"
    assert order["frequency"]["normalized"] == "twice daily"
    assert order["prescriber"]["normalized"] == "Dr. Luis Ortega"
    # Typed, not read: no page, nothing waiting, and never "accepted".
    for field in ("medication_name", "dose", "frequency", "start_date", "prescriber"):
        cell = order[field]
        assert cell["page"] is None and not cell["review_required"]
        assert cell["human_status"] == "edited" and cell["validation_status"] == "needs_review"
    assert body["orders"]["items"][0]["medication_id"] == order["id"]
    assert body["orders"]["items"][0]["by_name"] == "Dr. Luis Ortega"
    # Signed in the change log, and the doctor's own answer is already given.
    again = doctor.get(URL).json()
    actions = [event["action"] for event in again["audit"]]
    assert actions[-2:] == ["add_order", "confirm_prescription"]
    added = again["audit"][-2]
    assert added["signer_name"] == "Dr. Luis Ortega" and added["signature_status"] == "valid"
    assert added["new_value"] == "metformin 500 mg twice daily, from 2026-12-19"
    mine = next(p for p in again["prescriptions"] if p["medication_id"] == order["id"])
    assert mine["standing"] == "confirmed"
    # Every downstream list sees it.
    insurance = again["handoff"]["recipients"][0]
    assert order["id"] in [item["medication_id"] for item in insurance["ready"] + insurance["held"]]
    assert again["findings"]["medications_checked"] == before["findings"]["medications_checked"] + 1
    # The record still builds, with the order in it.
    record = build_record(
        "mini-case", title="Mini", outputs=tmp_path / "outputs", reviews=tmp_path / "review"
    )
    assert any(row["medication_id"] == order["id"] for row in record["values"])
    assert record_pdf(record)[:4] == b"%PDF"


def test_an_order_needs_a_name_a_dose_with_a_unit_a_frequency_and_a_date(tmp_path):
    doctor = _as(_client(tmp_path), "doctor")
    for change, word in (
        ({"medication_name": " "}, "name"),
        ({"dose": "500"}, "unit"),
        ({"frequency": "whenever"}, "how often"),
        ({"start_date": "soon"}, "date"),
    ):
        refused = doctor.post(f"{URL}/orders", json={**ORDER, "confirm": True, **change})
        assert refused.status_code == 422, refused.text
        assert word in refused.json()["detail"]
    assert not doctor.get(URL).json()["orders"]["items"]


def test_warnings_are_shown_before_an_order_is_saved(tmp_path):
    doctor = _as(_client(tmp_path), "doctor")
    existing = doctor.get(URL).json()["extraction"]["medications"][0]
    name = existing["medication_name"]["normalized"]
    asked = doctor.post(f"{URL}/orders", json={**ORDER, "medication_name": name})
    assert asked.status_code == 200 and asked.json()["saved"] is False
    kinds = [item["kind"] for item in asked.json()["warnings"]]
    assert "same_drug" in kinds
    assert not doctor.get(URL).json()["orders"]["items"]
    # A name that is not on the drug list is called out too.
    odd = doctor.post(f"{URL}/orders", json={**ORDER, "medication_name": "zzzfoo"})
    assert [item["kind"] for item in odd.json()["warnings"]] == ["name"]
    # Writing it anyway keeps what was shown in the signed log.
    saved = _write(doctor, medication_name=name)
    event = saved["event"]
    assert event["action"] == "add_order" and "already on this packet" in event["note"]


def test_only_a_doctor_changes_a_written_order_and_it_cannot_be_undone_to_a_reading(tmp_path):
    nurse = _client(tmp_path)
    doctor = _as(nurse, "doctor")
    order_id = _write(doctor)["medication_id"]
    for action in ("approve", "reject", "edit", "undo"):
        refused = nurse.post(
            f"{URL}/decisions",
            json={"medication_id": order_id, "field": "dose", "action": action, "value": "1 g"},
        )
        assert refused.status_code == 403, (action, refused.text)
    assert doctor.post(
        f"{URL}/decisions", json={"medication_id": order_id, "field": "dose", "action": "undo"}
    ).status_code == 403
    renamed = doctor.post(
        f"{URL}/decisions",
        json={"medication_id": order_id, "field": "prescriber", "action": "edit", "value": "Dr. X"},
    )
    assert renamed.status_code == 403
    changed = doctor.post(
        f"{URL}/decisions",
        json={"medication_id": order_id, "field": "dose", "action": "edit", "value": "850 mg"},
    )
    assert changed.status_code == 200, changed.text
    order = changed.json()["extraction"]["medications"][-1]
    assert order["dose"]["normalized"] == "850 mg"
    # The order changed, so the doctor's answer on it is open again.
    mine = next(p for p in changed.json()["prescriptions"] if p["medication_id"] == order_id)
    assert mine["standing"] == "open"


def test_a_written_order_makes_a_sign_off_stale_and_survives_starting_over(tmp_path):
    nurse = _client(tmp_path)
    _settle(nurse)
    doctor = _as(nurse, "doctor")
    assert doctor.post(f"{URL}/sign-off", json={"action": "sign"}).status_code == 200
    body = _write(doctor)
    assert body["sign_off"]["stale"] and not body["sign_off"]["signed"]
    after = nurse.post(f"{URL}/reset")
    assert after.status_code == 200, after.text
    assert [m["id"] for m in after.json()["extraction"]["medications"]][-1] == body["medication_id"]
    assert after.json()["orders"]["items"]


def test_a_doctor_removes_a_written_order_but_not_one_read_from_a_page(tmp_path):
    nurse = _client(tmp_path)
    doctor = _as(nurse, "doctor")
    read_id = doctor.get(URL).json()["extraction"]["medications"][0]["id"]
    order_id = _write(doctor)["medication_id"]
    assert nurse.post(f"{URL}/orders/cancel", json={"medication_id": order_id}).status_code == 403
    assert doctor.post(f"{URL}/orders/cancel", json={"medication_id": read_id}).status_code == 409
    gone = doctor.post(
        f"{URL}/orders/cancel", json={"medication_id": order_id, "reason": "Entered by mistake"}
    )
    assert gone.status_code == 200, gone.text
    assert order_id not in [m["id"] for m in gone.json()["extraction"]["medications"]]
    assert not gone.json()["orders"]["items"]
    event = gone.json()["event"]
    assert (event["action"], event["note"]) == ("cancel_order", "Entered by mistake")
    assert event["old_value"].startswith("metformin 500 mg")


def test_a_nurse_prepares_a_prior_authorization_request(tmp_path):
    nurse = _client(tmp_path)
    med = nurse.get(URL).json()["extraction"]["medications"][0]
    item = nurse.get(URL).json()["prior_auth"]["items"][0]
    assert item["status"] == "none"
    if item["held"]:
        # A value the insurer needs still waits for review.
        refused = nurse.post(f"{URL}/prior-auth", json={**REQUEST, "medication_id": med["id"]})
        assert refused.status_code == 409 and "cannot be prepared yet" in refused.json()["detail"]
        _settle(nurse)
    assert _as(nurse, "adjuster").post(
        f"{URL}/prior-auth", json={**REQUEST, "medication_id": med["id"]}
    ).status_code == 403
    short = nurse.post(
        f"{URL}/prior-auth", json={**REQUEST, "medication_id": med["id"], "reason": "needed"}
    )
    assert short.status_code == 422

    saved = nurse.post(f"{URL}/prior-auth", json={**REQUEST, "medication_id": med["id"]})
    assert saved.status_code == 200, saved.text
    body = saved.json()
    item = body["prior_auth"]["items"][0]
    assert item["status"] == "prepared" and body["prior_auth"]["prepared"] == 1
    assert item["request"]["by"] == "nurse" and item["request"]["role"] == "clinician"
    lines = {
        line["label"]: line["value"]
        for section in item["document"]["sections"]
        for line in section["lines"]
    }
    assert lines["Medication"] == med["medication_name"]["normalized"]
    assert lines["Why this medication is needed"] == REQUEST["reason"]
    assert lines["Diagnosis"] == "Type 2 diabetes"
    assert lines["Quantity and supply"] == "60 tablets, 30 days"
    assert lines["Medication list"] == "Not signed off by a doctor"
    assert "PRIOR AUTHORIZATION REQUEST" in item["text"] and REQUEST["tried"] in item["text"]
    assert "Not sent to anyone" in item["text"]
    event = body["event"]
    assert event["action"] == "prepare_prior_auth" and event["note"] == REQUEST["reason"]
    assert event["signature"] and event["signer_role"] == "clinician"

    pdf = nurse.get(f"{URL}/prior-auth/{med['id']}.pdf")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    assert "prior-authorization" in pdf.headers["content-disposition"]
    assert pdf.headers["cache-control"] == "private, no-store"


def test_a_request_goes_out_of_date_when_its_order_changes_and_can_be_taken_back(tmp_path):
    nurse = _client(tmp_path)
    _settle(nurse)
    med = nurse.get(URL).json()["extraction"]["medications"][0]
    body = {**REQUEST, "medication_id": med["id"]}
    assert nurse.post(f"{URL}/prior-auth", json=body).status_code == 200
    changed = nurse.post(
        f"{URL}/decisions",
        json={"medication_id": med["id"], "field": "dose", "action": "edit", "value": "40 mg"},
    )
    item = changed.json()["prior_auth"]["items"][0]
    assert item["status"] == "out_of_date" and "document" not in item
    assert changed.json()["prior_auth"]["prepared"] == 0
    # What was typed is kept for preparing it again.
    assert item["start"]["reason"] == REQUEST["reason"]
    assert nurse.get(f"{URL}/prior-auth/{med['id']}.pdf").status_code == 409
    again = nurse.post(f"{URL}/prior-auth", json=body)
    assert again.json()["prior_auth"]["items"][0]["status"] == "prepared"

    back = nurse.post(f"{URL}/prior-auth", json={"action": "withdraw", "medication_id": med["id"]})
    assert back.status_code == 200, back.text
    assert back.json()["prior_auth"]["items"][0]["status"] == "none"
    assert back.json()["event"]["action"] == "withdraw_prior_auth"
    twice = nurse.post(f"{URL}/prior-auth", json={"action": "withdraw", "medication_id": med["id"]})
    assert twice.status_code == 409


def test_a_request_for_a_written_order_says_who_wrote_it_and_goes_when_the_order_does(tmp_path):
    nurse = _client(tmp_path)
    doctor = _as(nurse, "doctor")
    order_id = _write(doctor)["medication_id"]
    saved = nurse.post(f"{URL}/prior-auth", json={**REQUEST, "medication_id": order_id})
    assert saved.status_code == 200, saved.text
    item = next(i for i in saved.json()["prior_auth"]["items"] if i["medication_id"] == order_id)
    assert "Order written in the app by Dr. Luis Ortega" in item["text"]
    gone = doctor.post(f"{URL}/orders/cancel", json={"medication_id": order_id})
    assert all(i["medication_id"] != order_id for i in gone.json()["prior_auth"]["items"])
    assert nurse.get(f"{URL}/prior-auth/{order_id}.pdf").status_code == 409


def test_a_person_who_is_not_assigned_the_patient_cannot_write_or_prepare(tmp_path):
    nurse = _client(tmp_path)
    admin = _as(nurse, "admin")
    for name in ("doctor", "nurse"):
        changed = admin.post(f"/api/accounts/{name}", json={"action": "assigned_only"})
        assert changed.status_code == 200, changed.text
    doctor = _as(nurse, "doctor")
    assert doctor.post(f"{URL}/orders", json={**ORDER, "confirm": True}).status_code == 403
    med_id = "anything"
    refused = nurse.post(f"{URL}/prior-auth", json={**REQUEST, "medication_id": med_id})
    assert refused.status_code == 403
    assert nurse.get(f"{URL}/prior-auth/{med_id}.pdf").status_code == 403
