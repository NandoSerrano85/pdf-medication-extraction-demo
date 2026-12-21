"""Reading the patient's name from every kind of input, and a person's choice."""

import json

import pytest
from fastapi.testclient import TestClient

from medextract.api import create_app
from medextract.facts import case_facts
from medextract.handoff import build_handoff
from medextract.models import Extraction
from medextract.patientname import (
    alike,
    clean_typed_name,
    close_on_file,
    patient_view,
    patients_on_file,
    read_patient,
    tidy_name,
)
from medextract.people import people_summary
from medextract.record import build_record
from medextract.review import change_log, decide_patient, load_for_review, reset_review
from test_api_and_llm import sign_in


def _packet(sample_extractions, *pages: tuple[str, str]) -> Extraction:
    """A sample packet with its pages replaced by ``(kind, text)``."""

    by_id, _destination = sample_extractions
    body = by_id["case-hale-htn"].model_dump(mode="json")
    body["pages"] = [
        {"page": number, "kind": kind, "char_count": len(text), "text": text}
        for number, (kind, text) in enumerate(pages, start=1)
    ]
    body["page_count"] = len(pages)
    return Extraction.model_validate(body)


# Packets with fixed words, each built on a typed sample packet. The kinds
# "voice" and "handwriting" are page kinds the name reader still handles, so
# a packet read elsewhere and loaded here is named the same way.
_FIXED = {
    "hand-reyes-note": [
        (
            "text",
            "Treatment request (fictional)\nPatient: Marisol Reyes. Member ID: SYN-48213.\n"
            "Requested: continued coverage of diabetes and blood pressure treatment.",
        ),
        ("handwriting", "Clinic note 3/14/2025\nMetformin 500 mg PO BID, start 3/14/2025"),
    ],
    "voice-park-dictation": [
        ("voice", "This is Dr. Elena Park dictating a note for Marisol Ray's.\nStart metformin."),
    ],
    "voice-osei-rounds": [("voice", "Dr. Kwame Osei, dictating.\nThe patient is Colinobara.")],
    "hand-brandt-rx": [("handwriting", "Prescriber: Dr. Tomas Brandt\nPt: Colin Abara 2/3/2025")],
    "hand-quinn-cursive": [("handwriting", "Pheschibeh: Dh. Noha Quinn\nSertraline 50 mg daily")],
}
_AS_READ = ("history-moreno-back", "dupes-chen-knee")


@pytest.fixture
def packets(tmp_path, sample_extractions):
    """Seven packets on disk with a review app's folders around them."""

    by_id, _destination = sample_extractions
    found = {case_id: by_id[case_id] for case_id in _AS_READ}
    for case_id, pages in _FIXED.items():
        body = by_id["case-hale-htn"].model_dump(mode="json")
        body["case_id"] = case_id
        body["pages"] = [
            {"page": number, "kind": kind, "char_count": len(text), "text": text}
            for number, (kind, text) in enumerate(pages, start=1)
        ]
        body["page_count"] = len(pages)
        found[case_id] = Extraction.model_validate(body)
    _write(tmp_path, found)
    return found, {"outputs": tmp_path / "outputs", "reviews": tmp_path / "review"}


def _write(root, found: dict[str, Extraction]) -> None:
    for case_id, extraction in found.items():
        folder = root / "outputs" / case_id
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "extraction.json").write_text(
            json.dumps(extraction.model_dump(mode="json")), encoding="utf-8"
        )
    samples = root / "samples"
    samples.mkdir(exist_ok=True)
    (samples / "manifest.json").write_text(
        json.dumps(
            {
                "synthetic": True,
                "cases": [
                    {"case_id": case_id, "file": f"{case_id}.pdf", "title": case_id}
                    for case_id in found
                ],
            }
        ),
        encoding="utf-8",
    )


def _app(root, user="nurse") -> TestClient:
    app = create_app(
        root=root, outputs=root / "outputs", reviews=root / "review",
        samples=root / "samples", inbox=root / "inbox",
    )
    return sign_in(TestClient(app), user)


@pytest.mark.parametrize(
    ("kind", "text", "name"),
    [
        ("text", "Patient: Dana Moreno", "Dana Moreno"),
        ("text", "PATIENT: DANA MORENO   DOB: 1/1/1970", "Dana Moreno"),
        ("text", "Pt: Reyes, Marisol", "Marisol Reyes"),
        ("text", "Patient Name\nREYES, MARISOL A.\nDate of Birth\n03/04/1961", "Marisol A Reyes"),
        ("text", "DOB: 03/04/1961    Patient Name: Marisol Reyes    MRN: 4411", "Marisol Reyes"),
        ("text", "Patient Name     Marisol Reyes     Sex  F", "Marisol Reyes"),
        ("text", "Date: 3/4/2025\nRE: Mr. Colin O'Bara\nDear Dr. Park,", "Colin O'Bara"),
        ("text", "Claimant: Jean-Luc de la Cruz (preferred: JL)", "Jean-Luc de la Cruz"),
        # A summary exported from an electronic record names the patient in
        # its title, and the generator's made-up names carry digits.
        ("text", "C-CDA R2.1 Patient Record: Abbie917 Adams676\nMedications", "Abbie Adams"),
        ("ocr", "Patient: Noel Singh\nDOB: 3/4/61", "Noel Singh"),
        ("handwriting", "Pt: Colin Abara 2/3/2025", "Colin Abara"),
        ("handwriting", "Patlent name - Marisol Reyes", "Marisol Reyes"),
        ("voice", "The patient is Colin O'Bara.", "Colin O'Bara"),
        ("voice", "This is Dr. Elena Park dictating a note for Marisol Ray's.", "Marisol Ray"),
        ("voice", "Seeing Dana Moreno today for back pain.", "Dana Moreno"),
        ("voice", "Mrs. Reyes is here for a follow up.", "Reyes"),
    ],
)
def test_the_name_is_read_from_every_kind_of_input(sample_extractions, kind, text, name):
    found = read_patient(_packet(sample_extractions, (kind, text)))["name"]
    assert found["value"] == name
    assert found["page"] == 1 and found["source_text"]


@pytest.mark.parametrize(
    "text",
    [
        "Patient: tolerating well",
        "Patient-reported outcomes were stable",
        "Pt may take Tylenol 650 mg q6h prn pain.",
        "Name: Lisinopril",
        "RE: Prior authorization request",
        "Patient: see attached",
        "Patient: not provided",
        "Prescriber: Dr. Tomas Brandt\nName: Dr. Elena Park\nParent: Dana Moreno",
        "SYNTHETIC FICTIONAL DOCUMENT - NOT A REAL PATIENT - NOT FOR CLINICAL USE",
    ],
)
def test_words_that_are_not_a_name_are_not_read_as_one(sample_extractions, text):
    for kind in ("text", "ocr", "handwriting"):
        assert read_patient(_packet(sample_extractions, (kind, text)))["name"] is None
    assert read_patient(_packet(sample_extractions, ("voice", "The patient is doing well.")))[
        "name"
    ] is None


def test_a_typed_name_is_clear_and_an_unclear_one_says_why(sample_extractions):
    clear = read_patient(_packet(sample_extractions, ("text", "Patient: Dana Moreno")))
    assert clear["reasons"] == []
    heard = read_patient(_packet(sample_extractions, ("voice", "The patient is Colinobara.")))
    assert any("recording" in reason for reason in heard["reasons"])
    assert any("one name" in reason for reason in heard["reasons"])
    written = read_patient(_packet(sample_extractions, ("handwriting", "Pt: Colin Abara")))
    assert written["reasons"] == ["It was read from handwriting."]
    scanned = read_patient(_packet(sample_extractions, ("ocr", "Pat1ent: Mar1sol Reyes")))
    assert scanned["name"]["value"] == "Mar1sol Reyes"
    assert scanned["reasons"] == ["It was read with characters that are not letters."]


def test_two_spellings_in_one_packet_are_both_offered(sample_extractions):
    reading = read_patient(
        _packet(
            sample_extractions,
            ("text", "Patient: Marisol Reyes"),
            ("handwriting", "Pt: Marisol Reyas"),
            ("voice", "Mrs. Reyes is here for a follow up."),
        )
    )
    # The typed page wins, the other spelling is a reason to look, and the
    # surname alone is the same name, not a third choice.
    assert reading["name"]["value"] == "Marisol Reyes"
    assert [other["value"] for other in reading["others"]] == ["Marisol Reyas"]
    assert reading["reasons"] == ["The packet also has it as Marisol Reyas on page 2."]


def test_another_patient_in_the_packet_is_a_choice_but_not_a_doubt(sample_extractions):
    by_id, _destination = sample_extractions
    reading = read_patient(by_id["dupes-chen-knee"])
    assert reading["name"]["value"] == "Lena Chen" and reading["reasons"] == []
    assert [other["value"] for other in reading["others"]] == ["Leon Chenoweth"]


def test_names_are_matched_by_look_and_sound():
    assert alike("Colinobara", "Colin O'Bara") >= 0.78
    assert alike("Marisol Ray", "Marisol Reyes") >= 0.78
    assert alike("Lena Chen", "Leon Chenoweth") < 0.78
    assert alike("Dana Moreno", "Dana Ruiz") < 0.78
    assert tidy_name("Reyes, Marisol, 54 y/o F") == "Marisol Reyes"
    assert tidy_name("Smith Jr, John") == "John Smith Jr"


def test_a_close_name_on_another_packet_is_offered(packets):
    by_id, _where = packets
    lines = [
        {"case_id": case_id, "patient": people_summary(extraction)["patient"]}
        for case_id, extraction in by_id.items()
    ]
    on_file = patients_on_file(lines)

    heard = patient_view(by_id["voice-park-dictation"], on_file=on_file)
    assert heard["status"] == "check" and heard["name"] == "Marisol Ray"
    assert [option["value"] for option in heard["options"]] == ["Marisol Ray", "Marisol Reyes"]
    assert any("close to Marisol Reyes" in reason for reason in heard["reasons"])

    # The recording and the handwritten order spell the same man two ways.
    rounds = patient_view(by_id["voice-osei-rounds"], on_file=on_file)
    assert "Colin Abara" in [option["value"] for option in rounds["options"]]

    # A typed name with nothing like it elsewhere needs nobody.
    assert patient_view(by_id["history-moreno-back"], on_file=on_file)["status"] == "clear"
    assert patient_view(by_id["hand-quinn-cursive"], on_file=on_file)["status"] == "missing"


def test_a_different_birth_date_or_record_number_is_another_person():
    on_file = patients_on_file(
        [
            {
                "case_id": "one",
                "patient": {
                    "key": "abbie adams", "name": "Abbie Adams",
                    "date_of_birth": "1/2/1960", "record_number": "A-1",
                },
            },
            {
                "case_id": "two",
                "patient": {
                    "key": "dana ruiz", "name": "Dana Ruiz",
                    "date_of_birth": None, "record_number": "B-7",
                },
            },
        ]
    )
    def close(patient):
        return close_on_file("Abby Adams", patient, on_file, case_id="x")

    assert [entry["value"] for entry in close({})] == ["Abbie Adams"]
    assert close({"date_of_birth": "03/04/1975"}) == []
    assert close({"record_number": "Z-9"}) == []
    # The same record number under another name is always worth a look.
    same = close({"record_number": "b7"})
    assert same[0]["value"] == "Dana Ruiz" and same[0]["same_record"] is True


def test_a_typed_name_is_tidied_or_refused():
    assert clean_typed_name("  Marisol   Reyes ") == "Marisol Reyes"
    assert clean_typed_name("Zoë O’Bara-Núñez Jr.") == "Zoë O’Bara-Núñez Jr."
    for bad in ("", "   ", "12345", "Marisol <b>", "x" * 81, "M"):
        with pytest.raises(ValueError):
            clean_typed_name(bad)


def test_a_corrected_name_is_used_everywhere_and_logged(packets):
    by_id, where = packets
    extraction, event = decide_patient(
        "voice-park-dictation", action="set", name="Marisol Reyes", reviewer="nurse", **where
    )
    assert extraction.patient_decision.action == "corrected"
    assert extraction.patient_decision.read == "Marisol Ray"
    assert (event.action, event.old_value, event.new_value) == (
        "correct_patient", "Marisol Ray", "Marisol Reyes",
    )
    assert event.signature

    # The packet now belongs with the patient's written packets.
    patient = people_summary(extraction)["patient"]
    assert patient["key"] == people_summary(by_id["hand-reyes-note"])["patient"]["key"]
    assert patient["name"] == "Marisol Reyes" and patient["read"] == "Marisol Ray"
    assert patient["decided"] is True and patient["check"] is False
    assert {fact["label"]: fact["value"] for fact in case_facts(extraction)}["Patient"] == (
        "Marisol Reyes"
    )
    pharmacy = {item["id"]: item for item in build_handoff(extraction)["recipients"]}["pharmacy"]
    assert {fact["label"]: fact["value"] for fact in pharmacy["facts"]}["Patient"] == (
        "Marisol Reyes"
    )
    record = build_record("voice-park-dictation", **where)
    assert record["patient"]["name"] == "Marisol Reyes"
    assert record["patient"]["standing"] == "Corrected by a person"
    assert record["log"][-1]["action_label"] == "corrected the patient's name"
    assert change_log("voice-park-dictation", reviews=where["reviews"])["signatures"]["valid"] == 1

    # Undo returns to the name as heard, and the log keeps both steps.
    extraction, event = decide_patient(
        "voice-park-dictation", action="undo", name=None, reviewer="nurse", **where
    )
    assert extraction.patient_decision is None
    assert (event.action, event.old_value, event.new_value) == (
        "undo_patient", "Marisol Reyes", "Marisol Ray",
    )
    assert people_summary(extraction)["patient"]["check"] is True
    with pytest.raises(ValueError):
        decide_patient("voice-park-dictation", action="undo", name=None, reviewer="nurse", **where)


def test_the_name_as_read_is_confirmed_not_corrected(packets):
    by_id, where = packets
    extraction, event = decide_patient(
        "hand-brandt-rx", action="set", name="colin abara", reviewer="nurse", **where
    )
    assert extraction.patient_decision.action == "confirmed"
    assert extraction.patient_decision.name == "Colin Abara"
    assert event.action == "confirm_patient"
    record = build_record("hand-brandt-rx", **where)
    assert record["patient"]["standing"] == "Confirmed by a person"
    assert not [item for item in record["open_items"] if item["kind"] == "Patient name"]
    # Starting the review over forgets the choice, like every other decision.
    reset_review("hand-brandt-rx", reviewer="nurse", **where)
    again, _stale = load_for_review("hand-brandt-rx", **where)
    assert again.patient_decision is None
    open_items = build_record("hand-brandt-rx", **where)["open_items"]
    assert [item["kind"] for item in open_items].count("Patient name") == 1


def test_a_packet_that_names_nobody_can_be_given_a_name(packets):
    by_id, where = packets
    extraction, event = decide_patient(
        "hand-quinn-cursive", action="set", name="Nora Quinn", reviewer="nurse", **where
    )
    assert extraction.patient_decision.read is None
    assert (event.old_value, event.new_value) == (None, "Nora Quinn")
    fact = {item["label"]: item for item in case_facts(extraction)}["Patient"]
    assert fact["value"] == "Nora Quinn" and fact["page"] is None


def test_the_screen_gets_the_choices_and_saves_the_pick(tmp_path, packets):
    client = _app(tmp_path)
    detail = client.get("/api/cases/voice-park-dictation").json()
    view = detail["patient_name"]
    assert view["status"] == "check" and view["decision"] is None
    assert [option["value"] for option in view["options"]] == ["Marisol Ray", "Marisol Reyes"]
    listed = {row["case_id"]: row for row in client.get("/api/cases").json()["cases"]}
    assert listed["voice-park-dictation"]["patient"]["check"] is True

    saved = client.post(
        "/api/cases/voice-park-dictation/patient", json={"action": "set", "name": "Marisol Reyes"}
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["patient_name"]["status"] == "decided"
    assert body["patient_name"]["decision"]["by"] == "nurse"
    assert body["people"]["patient"]["name"]["value"] == "Marisol Reyes"
    assert body["audit"][-1]["action"] == "correct_patient"
    # The list groups the recording with the patient's written packet.
    listed = {row["case_id"]: row for row in client.get("/api/cases").json()["cases"]}
    assert (
        listed["voice-park-dictation"]["patient"]["key"]
        == listed["hand-reyes-note"]["patient"]["key"]
    )
    assert listed["voice-park-dictation"]["patient"]["check"] is False

    undone = client.post("/api/cases/voice-park-dictation/patient", json={"action": "undo"})
    assert undone.json()["patient_name"]["status"] == "check"
    refused = client.post(
        "/api/cases/voice-park-dictation/patient", json={"action": "set", "name": "1234"}
    )
    assert refused.status_code == 400 and "letters" in refused.json()["detail"]


def test_only_a_reviewer_can_choose_the_name(tmp_path, packets):
    for user in ("adjuster", "admin"):
        client = _app(tmp_path, user)
        response = client.post(
            "/api/cases/voice-park-dictation/patient",
            json={"action": "set", "name": "Marisol Reyes"},
        )
        assert response.status_code == 403
    client = _app(tmp_path, "doctor")
    response = client.post(
        "/api/cases/voice-park-dictation/patient", json={"action": "set", "name": "Marisol Reyes"}
    )
    assert response.status_code == 200
    assert response.json()["patient_name"]["decision"]["by"] == "doctor"


def test_one_correction_can_go_to_packets_read_the_same_way(tmp_path, packets):
    by_id, _where = packets
    # The same recording arrives twice, so the same misheard name is on both.
    second = by_id["voice-park-dictation"].model_copy(update={"case_id": "voice-park-second"})
    _write(tmp_path, {**by_id, "voice-park-second": second})
    client = _app(tmp_path)
    view = client.get("/api/cases/voice-park-dictation").json()["patient_name"]
    assert [item["case_id"] for item in view["read_the_same"]] == ["voice-park-second"]

    refused = client.post(
        "/api/cases/voice-park-dictation/patient",
        json={"action": "set", "name": "Marisol Reyes", "also": ["hand-reyes-note"]},
    )
    assert refused.status_code == 409
    saved = client.post(
        "/api/cases/voice-park-dictation/patient",
        json={"action": "set", "name": "Marisol Reyes", "also": ["voice-park-second"]},
    )
    assert saved.status_code == 200 and saved.json()["also_changed"] == 1
    second = client.get("/api/cases/voice-park-second").json()
    assert second["patient_name"]["name"] == "Marisol Reyes"
    # Each packet has its own signed entry.
    assert second["audit"][-1]["action"] == "correct_patient"
    listed = {row["case_id"]: row["patient"] for row in client.get("/api/cases").json()["cases"]}
    # One patient record for all three, and the same written name.
    three = ("voice-park-dictation", "voice-park-second", "hand-reyes-note")
    assert len({listed[case_id]["key"] for case_id in three}) == 1
    assert listed["hand-reyes-note"]["key"].startswith("pt-")
    assert {listed[case_id]["name_key"] for case_id in three} == {"marisol reyes"}
