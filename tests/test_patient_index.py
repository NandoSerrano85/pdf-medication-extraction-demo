"""One record per patient across packets: matching, merging, splitting."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from reportlab.pdfgen import canvas

from medextract.api import create_app
from medextract.assignments import Assignments
from medextract.auth import PERMISSIONS, hash_password
from medextract.patientindex import PatientIndex, PatientIndexError, report
from medextract.pipeline import extract_pdf, write_outputs

PASSWORD = "a long enough pass phrase"


def _line(case_id, name, birth=None, number=None):
    return {
        "case_id": case_id,
        "patient": {"name": name, "date_of_birth": birth, "record_number": number},
    }


def _index(tmp_path, *lines) -> PatientIndex:
    index = PatientIndex(tmp_path / "review")
    index.sync(list(lines))
    return index


# ----------------------------------------------------------------------
# Matching


def test_the_same_name_with_nothing_against_it_is_one_patient(tmp_path):
    index = _index(
        tmp_path,
        _line("a", "Marisol Reyes", "03/04/1961", "MRN 4411"),
        _line("b", "MARISOL  REYES", "03/04/1961"),
        _line("c", "Marisol Reyes"),
    )
    assert len({index.patient_of(case) for case in "abc"}) == 1
    record = index.get(index.patient_of("a"))
    assert record["id"].startswith("pt-") and record["packets"] == 3
    assert record["name"] == "Marisol Reyes" and record["record_numbers"] == ["MRN 4411"]


def test_the_same_name_with_another_birth_date_is_another_patient(tmp_path):
    index = _index(
        tmp_path,
        _line("a", "John Smith", "01/02/1950"),
        _line("b", "John Smith", "07/08/1980"),
    )
    assert index.patient_of("a") != index.patient_of("b")
    # Never offered as the same person either.
    assert index.suggestions(index.patient_of("a")) == []
    # A third packet with only the name could be either. Nothing is guessed.
    index.sync([_line("c", "John Smith")])
    assert index.patient_of("c") not in (index.patient_of("a"), index.patient_of("b"))
    # The birth date settles it.
    index.sync([_line("d", "John Smith", "1980-07-08".replace("-", "/"))])
    assert index.patient_of("d") != index.patient_of("a")


def test_a_different_record_number_is_asked_about_not_decided(tmp_path):
    index = _index(
        tmp_path,
        _line("a", "Dana Moreno", None, "MRN 100"),
        _line("b", "Dana Moreno", None, "MRN 200"),
        _line("c", "Dana Moreno", "05/05/1975", "MRN 300"),
        _line("d", "Dana Moreno", "05/05/1975", "Member 900"),
    )
    assert index.patient_of("a") != index.patient_of("b")
    assert [item["why"] for item in index.suggestions(index.patient_of("a"))][0] == (
        "Same name, different record number"
    )
    # The same name and birth date is one person, whatever the numbers.
    assert index.patient_of("c") == index.patient_of("d")
    assert index.get(index.patient_of("c"))["record_numbers"] == ["MRN 300", "Member 900"]


def test_a_misread_name_follows_its_record_number(tmp_path):
    index = _index(
        tmp_path,
        _line("a", "Marisol Reyes", "03/04/1961", "MRN 4411"),
        _line("b", "Marisol Reyas", None, "mrn-4411"),
        _line("c", "Tomas Brandt", None, "MRN 4411"),
    )
    assert index.patient_of("a") == index.patient_of("b")
    # The same number under an unlike name is only asked about.
    assert index.patient_of("c") != index.patient_of("a")
    assert index.suggestions(index.patient_of("c"))[0]["why"] == (
        "Same record number, different name"
    )
    # The spelling the record has learned leads to it from now on.
    index.sync([_line("d", "Marisol Reyas")])
    assert index.patient_of("d") == index.patient_of("a")


def test_a_packet_without_a_name_has_no_record_until_a_person_gives_it_one(tmp_path):
    index = _index(tmp_path, _line("a", "Marisol Reyes"), _line("x", None, None, "MRN 1"))
    assert index.patient_of("x") is None
    reyes = index.patient_of("a")
    index.place("x", {"name": None}, reyes, by="nina")
    assert index.patient_of("x") == reyes and index.pinned("x")


def test_a_corrected_name_moves_the_packet_or_renames_its_own_record(tmp_path):
    index = _index(tmp_path, _line("a", "Marisol Reyes"), _line("b", "Marisol Ray"))
    reyes, ray = index.patient_of("a"), index.patient_of("b")
    assert reyes != ray
    index.sync([_line("b", "Marisol Reyes")])
    assert index.patient_of("b") == reyes and index.get(ray) is None
    # A packet alone in its record keeps the record under the new name, so
    # the people assigned to it keep it.
    index.sync([_line("z", "Colin Abara")])
    record = index.patient_of("z")
    index.sync([_line("z", "Colin O'Bara")])
    assert index.patient_of("z") == record and index.get(record)["name"] == "Colin O'Bara"


def test_everything_is_kept_across_a_restart_and_written_once(tmp_path):
    lines = [_line(f"case-{n}", f"Person {'abcdefghij'[n % 10]} Example", f"0{n % 9 + 1}/01/1970")
             for n in range(300)]  # fmt: skip
    index = _index(tmp_path, *lines)
    assert index.sync(lines) == 0
    again = PatientIndex(tmp_path / "review")
    assert again.sync(lines) == 0
    assert {again.patient_of(line["case_id"]) for line in lines} == {
        index.patient_of(line["case_id"]) for line in lines
    }
    assert again.counts()["packets"] == 300


def test_the_report_says_how_existing_packets_carry_over():
    found = report(
        [
            _line("a", "John Smith", "01/02/1950"),
            _line("b", "John Smith", "07/08/1980"),
            _line("c", "Marisol Reyes"),
            _line("d", "Marisol Reyes"),
            _line("e", None),
        ]
    )
    assert found == {
        "packets": 5,
        "packets_without_a_name": 1,
        "patients": 3,
        "patients_with_more_than_one_packet": 1,
        "written_names": 2,
        "names_kept_apart": 1,
    }


# ----------------------------------------------------------------------
# Merge, split, undo


def test_a_merge_moves_the_packets_and_can_be_undone(tmp_path):
    index = _index(
        tmp_path,
        _line("a", "Marisol Reyes", None, "MRN 1"),
        _line("b", "Marisol Ray", None, "MRN 2"),
        _line("c", "Marisol Ray", None, "MRN 2"),
    )
    reyes, ray = index.patient_of("a"), index.patient_of("b")
    assert [item["id"] for item in index.suggestions(reyes)] == [ray]
    action = index.merge(reyes, ray, by="nina", case_id="a")
    assert action["text"] == (
        "Merged the record of Marisol Ray into the record of Marisol Reyes (2 packets moved)"
    )
    assert {index.patient_of(case) for case in "abc"} == {reyes}
    assert index.get(ray)["merged_into"] == reyes and index.suggestions(reyes) == []
    # A later packet under the merged spelling goes to the merged record.
    index.sync([_line("d", "Marisol Ray", None, "MRN 2")])
    assert index.patient_of("d") == reyes
    with pytest.raises(PatientIndexError):
        index.merge(reyes, ray, by="nina", case_id="a")

    undone = index.undo(action["id"], by="nina", case_id="a")
    assert undone["text"].startswith("Undid: Merged the record of Marisol Ray")
    assert index.patient_of("a") == reyes and index.patient_of("b") == ray
    assert index.get(ray)["merged_into"] is None
    with pytest.raises(PatientIndexError, match="already undone"):
        index.undo(action["id"], by="nina", case_id="a")


def test_a_packet_moved_out_stays_out_and_the_question_is_not_asked_again(tmp_path):
    index = _index(tmp_path, _line("a", "John Smith"), _line("b", "John Smith"))
    shared = index.patient_of("a")
    with pytest.raises(PatientIndexError, match="only packet"):
        _index(tmp_path, _line("solo", "Dana Moreno")).move_out("solo", {}, by="nina")
    action = index.move_out("b", {"name": "John Smith"}, by="nina")
    own = index.patient_of("b")
    assert own != shared and index.pinned("b")
    assert index.suggestions(shared) == [] and index.suggestions(own) == []
    # The automatic match leaves a packet a person placed.
    index.sync([_line("b", "John Smith", "01/01/1970")])
    assert index.patient_of("b") == own
    # A new packet with that name could be either, so it is its own record.
    index.sync([_line("c", "John Smith")])
    assert index.patient_of("c") not in (shared, own)
    index.undo(action["id"], by="nina", case_id="b")
    assert index.patient_of("b") == shared and index.get(own) is None


def test_an_undo_is_refused_when_newer_work_would_be_lost(tmp_path):
    index = _index(
        tmp_path, _line("a", "Ann Lee", None, "1111"), _line("b", "Ann Leigh", None, "2222"),
        _line("c", "Ann Li", None, "3333"),
    )  # fmt: skip
    one, two, three = (index.patient_of(case) for case in "abc")
    first = index.merge(one, two, by="nina", case_id="a")
    index.merge(three, one, by="nina", case_id="c")
    with pytest.raises(PatientIndexError, match="newer change"):
        index.undo(first["id"], by="nina", case_id="a")


def test_two_records_noted_as_different_people_are_not_offered_again(tmp_path):
    index = _index(
        tmp_path, _line("a", "Ann Lee", None, "1111"), _line("b", "Ann Lee", None, "2222")
    )
    one, two = index.patient_of("a"), index.patient_of("b")
    assert index.suggestions(one)
    action = index.keep_apart(one, two, by="nina", case_id="a")
    assert index.suggestions(one) == [] and index.suggestions(two) == []
    index.undo(action["id"], by="nina", case_id="a")
    assert index.suggestions(one)


# ----------------------------------------------------------------------
# Through the API

PACKETS = {
    "reyes-1": ("Marisol Reyes", "03/04/1961", "MRN 4411"),
    "reyes-2": ("Marisol Reyes", "03/04/1961", None),
    "ray": ("Marisol Ray", None, "MRN 9000"),
    "smith-old": ("John Smith", "01/02/1950", None),
    "smith-young": ("John Smith", "07/08/1980", None),
    "noname": (None, None, None),
}
PEOPLE = {
    "nina": ("Nina Nurse", "clinician"),
    "nate": ("Nate Nurse", "clinician"),
    "adam": ("Adam Adjuster", "adjuster"),
    "boss": ("Boss", "admin"),
}


def _pdf(path: Path, name, birth, number) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pdf = canvas.Canvas(str(path), pagesize=(612, 792))
    pdf.setFont("Times-Roman", 11)
    pdf.drawString(48, 740, "SYNTHETIC FICTIONAL DOCUMENT - NOT A REAL PATIENT")
    y = 720
    for label, value in (("Patient", name), ("DOB", birth), ("MRN", number)):
        if value:
            pdf.drawString(48, y, f"{label}: {value.removeprefix('MRN ')}")
            y -= 16
    pdf.drawString(48, 660, "1. Lisinopril 10 mg by mouth once daily.")
    pdf.drawString(48, 644, "Start date: January 15, 2024. Prescriber: Dr. Elena Cho.")
    pdf.save()


def _app(tmp_path: Path, packets=PACKETS):
    cases = []
    for case_id, (name, birth, number) in packets.items():
        pdf = tmp_path / "samples" / f"{case_id}.pdf"
        _pdf(pdf, name, birth, number)
        cases.append({"case_id": case_id, "file": pdf.name, "title": case_id, "synthetic": True})
        write_outputs(extract_pdf(pdf, provider="offline", case_id=case_id), tmp_path / "outputs")
    (tmp_path / "samples" / "manifest.json").write_text(
        json.dumps({"synthetic": True, "cases": cases}), encoding="utf-8"
    )
    users = tmp_path / "users.yaml"
    hashed = hash_password(PASSWORD)
    users.write_text(
        "users:\n"
        + "".join(
            f"  - username: {username}\n    name: {name}\n    role: {role}\n"
            f"    password_hash: {hashed}\n"
            for username, (name, role) in PEOPLE.items()
        ),
        encoding="utf-8",
    )
    return create_app(
        root=tmp_path, outputs=tmp_path / "outputs", reviews=tmp_path / "review",
        samples=tmp_path / "samples", inbox=tmp_path / "inbox", users=users,
    )  # fmt: skip


def _as(app, username: str) -> TestClient:
    client = TestClient(app)
    done = client.post("/api/login", json={"username": username, "password": PASSWORD})
    assert done.status_code == 200, done.text
    return client


def _keys(client) -> dict[str, str | None]:
    rows = client.get("/api/cases").json()["cases"]
    return {row["case_id"]: row["patient"]["key"] for row in rows}


def _give(app, username: str, *records: str) -> None:
    done = _as(app, "boss").post(
        "/api/assignments",
        json={"username": username, "action": "assign", "ids": [f"patient:{r}" for r in records]},
    )
    assert done.status_code == 200, done.text


def _change(client, case_id, **body):
    return client.post(f"/api/cases/{case_id}/patient-record", json=body)


def test_the_list_groups_packets_by_patient_record(tmp_path):
    keys = _keys(_as(_app(tmp_path), "boss"))
    assert keys["reyes-1"] == keys["reyes-2"] and keys["reyes-1"].startswith("pt-")
    assert keys["smith-old"] != keys["smith-young"]
    assert keys["ray"] not in (keys["reyes-1"], None)
    assert keys["noname"] is None


def test_the_packet_shows_its_record_and_who_may_be_the_same_person(tmp_path):
    app = _app(tmp_path)
    record = _as(app, "boss").get("/api/cases/ray").json()["patient_record"]
    assert record["name"] == "Marisol Ray" and record["packets"] == 1
    assert record["can_change"] is True and record["placed"] is False
    assert [(item["name"], item["packets"], item["why"]) for item in record["suggestions"]] == [
        ("Marisol Reyes", 2, "The name is close")
    ]
    assert record["changes"] == []


def test_who_may_merge(tmp_path):
    for role in ("clinician", "doctor", "admin"):
        assert "link_patients" in PERMISSIONS[role]
    assert "link_patients" not in PERMISSIONS["adjuster"]
    app = _app(tmp_path)
    keys = _keys(_as(app, "boss"))
    _give(app, "adam", keys["ray"], keys["reyes-1"])
    adam = _as(app, "adam")
    assert adam.get("/api/cases/ray").json()["patient_record"]["can_change"] is False
    assert _change(adam, "ray", action="merge", other=keys["reyes-1"]).status_code == 403


def test_a_merge_is_signed_on_every_packet_it_moved_and_undo_puts_it_back(tmp_path):
    app = _app(tmp_path)
    boss = _as(app, "boss")
    keys = _keys(boss)
    _give(app, "nina", keys["reyes-1"])
    _give(app, "nate", keys["ray"])
    nina = _as(app, "nina")
    # Nina cannot merge in a record that is not assigned to her.
    assert _change(nina, "reyes-1", action="merge", other=keys["ray"]).status_code == 403
    _give(app, "nina", keys["ray"])

    merged = _change(nina, "reyes-1", action="merge", other=keys["ray"])
    assert merged.status_code == 200, merged.text
    body = merged.json()
    assert body["patient_record"]["packets"] == 3 and body["patient_record"]["suggestions"] == []
    assert body["event"]["action"] == "merge_patient"
    assert body["event"]["signer_name"] == "Nina Nurse" and body["event"]["signature"]
    change = body["patient_record"]["changes"][0]
    assert change["id"] == body["change"] and change["by_name"] == "Nina Nurse"
    assert len(set(_keys(boss)[case] for case in ("reyes-1", "reyes-2", "ray"))) == 1
    # The packet that moved has its own signed entry.
    moved = boss.get("/api/cases/ray").json()
    assert moved["audit"][-1]["action"] == "merge_patient"
    assert moved["audit"][-1]["check_key"] == change["id"]
    assert moved["signatures"]["problems"] == 0
    # People assigned to either record see the merged one.
    assert set(_keys(_as(app, "nate"))) == {"reyes-1", "reyes-2", "ray"}

    undone = _change(nina, "reyes-1", action="undo", change=change["id"])
    assert undone.status_code == 200, undone.text
    assert undone.json()["event"]["action"] == "undo_patient_link"
    after = _keys(boss)
    assert after["ray"] == keys["ray"] and after["reyes-1"] == keys["reyes-1"]
    # Everyone is back to the patients they had.
    assert set(_keys(_as(app, "nate"))) == {"ray"}
    assert _change(nina, "reyes-1", action="undo", change=change["id"]).status_code == 409


def test_a_packet_is_moved_out_of_a_wrong_record_and_keeps_its_people(tmp_path):
    app = _app(tmp_path)
    boss = _as(app, "boss")
    keys = _keys(boss)
    _give(app, "nina", keys["reyes-1"])
    nina = _as(app, "nina")
    assert _change(nina, "ray", action="split").status_code == 403
    split = _change(nina, "reyes-2", action="split")
    assert split.status_code == 200, split.text
    record = split.json()["patient_record"]
    assert record["packets"] == 1 and record["placed"] is True and record["suggestions"] == []
    assert split.json()["event"]["action"] == "split_patient"
    after = _keys(nina)
    assert set(after) == {"reyes-1", "reyes-2"} and after["reyes-1"] != after["reyes-2"]
    # The only packet in a record cannot be split from itself.
    assert _change(nina, "reyes-2", action="split").status_code == 409
    undone = _change(nina, "reyes-2", action="undo", change=split.json()["change"])
    assert undone.status_code == 200
    assert len(set(_keys(nina).values())) == 1


def test_a_packet_without_a_name_is_put_in_a_record_found_by_search(tmp_path):
    app = _app(tmp_path)
    boss = _as(app, "boss")
    found = boss.post("/api/patient-records/find", json={"q": "reyes 1961"}).json()
    assert found["found"] == 1 and found["rows"][0]["packets"] == 2
    placed = _change(boss, "noname", action="place", other=found["rows"][0]["id"])
    assert placed.status_code == 200, placed.text
    assert placed.json()["patient_record"]["packets"] == 3
    assert _keys(boss)["noname"] == found["rows"][0]["id"]
    # A person sees only the records assigned to them in the search.
    nina = _as(app, "nina")
    assert nina.post("/api/patient-records/find", json={"q": "reyes"}).json()["found"] == 0


def test_assignments_made_by_written_name_are_carried_over(tmp_path):
    app = _app(tmp_path)
    reviews = tmp_path / "review"
    # As PR 89 stored them: by the written name, before any index.
    Assignments(reviews).change("nina", patients=["john smith", "someone gone"])
    Assignments(reviews).change("nate", patients=["marisol reyes"])
    assert set(_keys(_as(app, "nina"))) == {"smith-old", "smith-young"}
    assert set(_keys(_as(app, "nate"))) == {"reyes-1", "reyes-2"}
    kept = json.loads((reviews / ".assignments.route.json").read_text())
    assert all(key.startswith("pt-") for key in kept["patients"])
    assert kept["names"] == {"someone gone": ["nina"]}
    rows = _as(app, "boss").post("/api/assignments/find", json={"q": "smith"}).json()["rows"]
    assert [row["people"] for row in rows] == [["nina"], ["nina"]]
