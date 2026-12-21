"""A nurse, doctor or adjuster sees only the patients assigned to them."""

import json
from pathlib import Path

from fastapi.testclient import TestClient
from reportlab.pdfgen import canvas

from medextract.api import create_app
from medextract.assignments import Assignments
from medextract.auth import PERMISSIONS, UserStore, hash_password
from medextract.pipeline import extract_pdf, write_outputs
from test_auth import _log

PASSWORD = "a long enough pass phrase"
PATIENTS = {"reyes": "Marisol Reyes", "okafor": "Daniel Okafor", "noname": None}
PEOPLE = {
    "nina": ("Nina Nurse", "clinician", False),
    "nate": ("Nate Nurse", "clinician", False),
    "dora": ("Dr. Elena Cho", "doctor", False),
    "adam": ("Adam Adjuster", "adjuster", False),
    "chief": ("Charge Nurse", "clinician", True),
    "boss": ("Boss", "admin", False),
}


def _pdf(path: Path, patient: str | None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pdf = canvas.Canvas(str(path), pagesize=(612, 792))
    pdf.setFont("Times-Roman", 11)
    pdf.drawString(48, 720, "SYNTHETIC FICTIONAL DOCUMENT - NOT A REAL PATIENT")
    if patient:
        pdf.drawString(48, 700, f"Patient: {patient}")
    pdf.drawString(48, 680, "1. Lisinopril 10 mg by mouth once daily.")
    pdf.drawString(48, 664, "Start date: January 15, 2024. Prescriber: Dr. Elena Cho.")
    pdf.save()


def _app(tmp_path: Path):
    cases = []
    for case_id, patient in PATIENTS.items():
        pdf = tmp_path / "samples" / f"{case_id}.pdf"
        _pdf(pdf, patient)
        cases.append({"case_id": case_id, "file": pdf.name, "title": case_id, "synthetic": True})
        write_outputs(
            extract_pdf(pdf, provider="offline", case_id=case_id), tmp_path / "outputs"
        )
    (tmp_path / "samples" / "manifest.json").write_text(
        json.dumps({"synthetic": True, "cases": cases}), encoding="utf-8"
    )
    users = tmp_path / "users.yaml"
    hashed = hash_password(PASSWORD)
    users.write_text(
        "users:\n"
        + "".join(
            f"  - username: {username}\n    name: {name}\n    role: {role}\n"
            f"    password_hash: {hashed}\n" + ("    all_patients: true\n" if everyone else "")
            for username, (name, role, everyone) in PEOPLE.items()
        ),
        encoding="utf-8",
    )
    return create_app(
        root=tmp_path,
        outputs=tmp_path / "outputs",
        reviews=tmp_path / "review",
        samples=tmp_path / "samples",
        inbox=tmp_path / "inbox",
        users=users,
    )


def _as(app, username: str) -> TestClient:
    client = TestClient(app)
    done = client.post("/api/login", json={"username": username, "password": PASSWORD})
    assert done.status_code == 200, done.text
    return client


def _listed(client: TestClient) -> set[str]:
    return {case["case_id"] for case in client.get("/api/cases").json()["cases"]}


def _find(client: TestClient, **search):
    return client.post("/api/assignments/find", json=search)


def _pid(app, name: str) -> str:
    """The assignment row of the patient record with this name."""

    rows = _find(_as(app, "boss"), q=name).json()["rows"]
    assert len(rows) == 1, rows
    return rows[0]["id"]


def _assign(admin: TestClient, username: str, *ids: str, action: str = "assign"):
    return admin.post(
        "/api/assignments", json={"username": username, "action": action, "ids": list(ids)}
    )


def test_only_an_admin_assigns(tmp_path):
    assert "assign" in PERMISSIONS["admin"]
    for role in ("clinician", "doctor", "adjuster"):
        assert "assign" not in PERMISSIONS[role]
    app = _app(tmp_path)
    for username in ("nina", "dora", "adam", "chief"):
        person = _as(app, username)
        assert _find(person).status_code == 403
        assert _assign(person, username, "patient:pt-000000000000").status_code == 403


def test_nothing_is_seen_until_a_patient_is_assigned(tmp_path):
    app = _app(tmp_path)
    for username in ("nina", "dora", "adam"):
        person = _as(app, username)
        assert _listed(person) == set()
        assert person.get("/api/me").json()["user"]["sees_all"] is False
    # An admin sees every patient, and so does an account marked that way.
    assert _listed(_as(app, "boss")) == set(PATIENTS)
    chief = _as(app, "chief")
    assert _listed(chief) == set(PATIENTS)
    assert chief.get("/api/me").json()["user"]["sees_all"] is True


def test_an_assigned_patient_is_seen_by_that_person_only(tmp_path):
    app = _app(tmp_path)
    admin = _as(app, "boss")
    done = _assign(admin, "nina", _pid(app, "Marisol Reyes"))
    assert done.status_code == 200 and done.json()["changed"] == 1
    nina, nate = _as(app, "nina"), _as(app, "nate")
    assert _listed(nina) == {"reyes"}
    assert _listed(nate) == set()
    seen = nina.get("/api/cases/reyes")
    assert seen.status_code == 200
    assert seen.json()["assigned"] == [
        {"username": "nina", "name": "Nina Nurse", "role": "clinician"}
    ]
    # The log says who assigned whom, by packet, never by the patient's name.
    entry = next(e for e in _log(tmp_path) if e["action"] == "patient_assigned")
    assert (entry["user"], entry["detail"], entry["case_id"]) == ("boss", "nina", "reyes")
    assert "Marisol" not in json.dumps([e for e in _log(tmp_path) if e["action"] != "view_case"])


def test_a_packet_that_is_not_yours_cannot_be_reached_by_its_address(tmp_path):
    app = _app(tmp_path)
    _assign(_as(app, "boss"), "nina", _pid(app, "Marisol Reyes"))
    nina = _as(app, "nina")
    med = nina.get("/api/cases/reyes").json()["extraction"]["medications"][0]
    decision = {"medication_id": med["id"], "field": "dose", "action": "approve"}
    refused = [
        nina.get("/api/cases/okafor"),
        nina.get("/api/cases/okafor/pages/1.png"),
        nina.post("/api/cases/okafor/decisions", json=decision),
        nina.post("/api/cases/okafor/patient", json={"action": "set", "name": "Marisol Reyes"}),
        nina.post("/api/cases/okafor/reset"),
        nina.get("/api/cases/okafor/handoff/insurance.csv"),
        nina.get("/api/cases/okafor/record.json"),
        nina.get("/api/cases/noname"),
        nina.get("/api/cases/never-existed"),
    ]
    assert [answer.status_code for answer in refused] == [403] * len(refused)
    assert refused[0].json()["detail"] == "This patient is not assigned to you."
    assert "Okafor" not in "".join(answer.text for answer in refused)
    denied = [e for e in _log(tmp_path) if e["action"] == "denied"]
    assert denied[0]["case_id"] == "okafor" and denied[0]["detail"] == "not assigned"
    # The same holds for a doctor and an adjuster.
    signed = _as(app, "dora").post("/api/cases/reyes/sign-off", json={"action": "sign"})
    assert signed.status_code == 403
    routed = _as(app, "adam").post("/api/cases/reyes/route", json={"status": "ready"})
    assert routed.status_code == 403
    # Her own patient still works.
    assert nina.post("/api/cases/reyes/decisions", json=decision).status_code == 200


def test_taking_a_person_off_a_patient_closes_it_again(tmp_path):
    app = _app(tmp_path)
    admin = _as(app, "boss")
    _assign(admin, "adam", _pid(app, "Daniel Okafor"))
    adam = _as(app, "adam")
    assert adam.get("/api/cases/okafor").status_code == 200
    off = _assign(admin, "adam", _pid(app, "Daniel Okafor"), action="unassign")
    assert off.json()["changed"] == 1
    Assignments._CACHE_SECONDS = 0  # the test does not wait out the short cache
    try:
        assert adam.get("/api/cases/okafor").status_code == 403
        assert _listed(adam) == set()
    finally:
        Assignments._CACHE_SECONDS = 2.0


def test_a_doctor_is_listed_only_their_prescriptions_on_assigned_patients(tmp_path):
    app = _app(tmp_path)
    dora = _as(app, "dora")
    # Dr. Cho wrote every order here, and that alone shows her none of them.
    assert dora.get("/api/my-prescriptions").json()["prescriptions"] == []
    _assign(_as(app, "boss"), "dora", _pid(app, "Daniel Okafor"))
    rows = dora.get("/api/my-prescriptions").json()["prescriptions"]
    assert {row["case_id"] for row in rows} == {"okafor"}


def test_a_packet_without_a_name_is_assigned_by_itself(tmp_path):
    app = _app(tmp_path)
    admin = _as(app, "boss")
    rows = {row["id"]: row for row in _find(admin).json()["rows"]}
    assert set(rows) == {_pid(app, "Marisol Reyes"), _pid(app, "Daniel Okafor"), "packet:noname"}
    assert rows["packet:noname"]["name"] is None and rows["packet:noname"]["title"] == "noname"
    assert _assign(admin, "nate", "packet:noname").status_code == 200
    assert _listed(_as(app, "nate")) == {"noname"}


def test_the_admin_list_searches_counts_and_assigns_everyone_found(tmp_path):
    app = _app(tmp_path)
    admin = _as(app, "boss")
    body = _find(admin).json()
    assert (body["total"], body["unassigned"], body["found"]) == (3, 3, 3)
    # Only people who see by assignment can be chosen. The admin is not one.
    assert {person["username"] for person in body["people"]} == {
        "nina", "nate", "dora", "adam", "chief",
    }  # fmt: skip
    found = _find(admin, q="okafor").json()
    assert [row["name"] for row in found["rows"]] == ["Daniel Okafor"]
    _assign(admin, "nina", _pid(app, "Marisol Reyes"))
    left = _find(admin, unassigned=True).json()
    assert left["found"] == 2 and left["unassigned"] == 2
    everyone = admin.post(
        "/api/assignments",
        json={"username": "nate", "action": "assign", "everyone_found": True, "unassigned": True},
    )
    assert everyone.status_code == 200 and everyone.json()["rows"] == 2
    assert _listed(_as(app, "nate")) == {"okafor", "noname"}
    people = {p["username"]: p for p in _find(admin).json()["people"]}
    assert people["nina"]["patients"] == 1 and people["nate"]["patients"] == 2


def test_an_assignment_needs_a_real_person_and_a_row_that_is_still_there(tmp_path):
    app = _app(tmp_path)
    admin = _as(app, "boss")
    assert _assign(admin, "boss", _pid(app, "Marisol Reyes")).status_code == 422
    assert _assign(admin, "nobody", _pid(app, "Marisol Reyes")).status_code == 422
    assert _assign(admin, "nina", "patient:someone else").status_code == 409


def test_a_person_keeps_the_packet_they_added(tmp_path):
    app = _app(tmp_path)
    nina = _as(app, "nina")
    target = tmp_path / "new.pdf"
    _pdf(target, "Tomas Varga")
    sent = nina.post(
        "/api/inbox", content=target.read_bytes(), headers={"X-File-Name": "new.pdf"}
    )
    assert sent.status_code == 200, sent.text
    case_id = sent.json()["case_id"]
    assert _listed(nina) == {case_id}
    assert nina.get(f"/api/cases/{case_id}").status_code == 200
    assert _listed(_as(app, "nate")) == set()
    assert _as(app, "nate").get(f"/api/inbox/{case_id}").status_code == 403


def test_choosing_a_name_does_not_take_the_packet_from_the_person_working_on_it(tmp_path):
    app = _app(tmp_path)
    _assign(_as(app, "boss"), "nina", _pid(app, "Marisol Reyes"))
    nina = _as(app, "nina")
    changed = nina.post(
        "/api/cases/reyes/patient", json={"action": "set", "name": "Marisol Reyes-Ortiz"}
    )
    assert changed.status_code == 200, changed.text
    assert nina.get("/api/cases/reyes").status_code == 200
    assert _listed(nina) == {"reyes"}


def test_a_close_name_on_someone_elses_patient_is_not_shown(tmp_path):
    app = _app(tmp_path)
    # A fourth packet, one letter from Marisol Reyes.
    pdf = tmp_path / "samples" / "reyas.pdf"
    _pdf(pdf, "Marisol Reyas")
    write_outputs(extract_pdf(pdf, provider="offline", case_id="reyas"), tmp_path / "outputs")
    manifest = tmp_path / "samples" / "manifest.json"
    data = json.loads(manifest.read_text())
    data["cases"].append({"case_id": "reyas", "file": "reyas.pdf", "title": "reyas"})
    manifest.write_text(json.dumps(data))
    app = _app_again(tmp_path)
    _assign(_as(app, "boss"), "nina", _pid(app, "Marisol Reyas"))
    mine = _as(app, "nina").get("/api/cases/reyas").json()["patient_name"]
    everything = _as(app, "boss").get("/api/cases/reyas").json()["patient_name"]
    assert "Reyes" in json.dumps(everything)
    assert "Reyes" not in json.dumps(mine)


def _app_again(tmp_path: Path):
    return create_app(
        root=tmp_path,
        outputs=tmp_path / "outputs",
        reviews=tmp_path / "review",
        samples=tmp_path / "samples",
        inbox=tmp_path / "inbox",
        users=tmp_path / "users.yaml",
    )


def test_an_admin_lets_an_account_see_all_patients_and_takes_it_back(tmp_path):
    app = _app(tmp_path)
    admin, nina = _as(app, "boss"), _as(app, "nina")
    assert _listed(nina) == set()
    assert admin.post("/api/accounts/nina", json={"action": "all_patients"}).status_code == 200
    UserStore._CACHE_SECONDS = 0
    try:
        assert _listed(nina) == set(PATIENTS)
        rows = {row["username"]: row for row in admin.get("/api/accounts").json()["accounts"]}
        assert rows["nina"]["sees_all"] is True and rows["nate"]["sees_all"] is False
        assert admin.post("/api/accounts/nina", json={"action": "assigned_only"}).status_code == 200
        assert _listed(nina) == set()
    finally:
        UserStore._CACHE_SECONDS = 5.0
    # An admin always sees all, so there is nothing to switch.
    assert admin.post("/api/accounts/boss", json={"action": "assigned_only"}).status_code == 422
    actions = [e["action"] for e in _log(tmp_path)]
    assert "account_sees_all" in actions and "account_assigned_only" in actions


def test_the_demo_sign_ins_still_see_the_sample_packets():
    store = UserStore()
    for username in ("nurse", "doctor", "adjuster", "admin"):
        assert store.get(username).sees_all is True
