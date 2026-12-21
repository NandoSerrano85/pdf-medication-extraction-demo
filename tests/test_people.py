"""Who a packet connects: patient, doctors, insurance and pharmacy."""

from medextract.handoff import build_handoff
from medextract.people import doctor_key, patient_key, people, people_summary
from test_api_and_llm import _client


def test_patient_doctors_and_insurer_are_read_with_their_page(sample_extractions):
    by_id, _destination = sample_extractions
    extraction = by_id["history-moreno-back"]
    found = people(extraction, handoff=build_handoff(extraction))

    assert found["patient"]["name"]["value"] == "Dana Moreno"
    assert found["patient"]["name"]["page"] == 1
    assert found["patient"]["record_number"]["value"] == "SYN-30011"
    assert found["insurance"]["insurer"]["value"].startswith("Cascade Workers Fund")
    assert found["insurance"]["claim_number"]["value"] == "SYN-30011"
    names = [doctor["name"] for doctor in found["doctors"]]
    assert names == ["Dr. Priya Nair", "Dr. Marcus Webb"]
    assert found["doctors"][0]["requesting"] is True
    assert found["doctors"][1]["requesting"] is False
    # Every medication with a prescriber belongs to exactly one doctor.
    owned = [mid for doctor in found["doctors"] for mid in doctor["medication_ids"]]
    assert len(owned) == len(set(owned))
    ready = found["insurance"]["ready"] + found["insurance"]["held"]
    assert ready == len(extraction.medications)


def _with_page(extraction, text: str):
    from medextract.models import PageRecord

    page = PageRecord(page=1, kind="text", char_count=len(text), text=text)
    return extraction.model_copy(update={"pages": [page]})


def test_nothing_is_made_up_when_the_packet_names_nobody(sample_extractions):
    by_id, _destination = sample_extractions
    nobody = _with_page(by_id["case-hale-htn"], "Clinic note\nSertraline 50 mg daily")
    summary = people_summary(nobody)
    assert summary["patient"] == {
        "key": None, "name": None, "date_of_birth": None, "record_number": None,
        "check": False, "decided": False, "read": None,
    }
    assert summary["insurance"]["insurer"] is None
    # A packet with no insurer line is never given one.
    assert people_summary(by_id["case-hale-htn"])["insurance"]["insurer"] is None


def test_a_second_label_on_the_line_is_not_part_of_the_name(sample_extractions):
    by_id, _destination = sample_extractions
    packet = _with_page(
        by_id["case-hale-htn"], "Patient: Marisol Reyes. Member ID: SYN-48213.\nLisinopril 10 mg"
    )
    assert people_summary(packet)["patient"]["name"] == "Marisol Reyes"


def test_the_same_person_matches_across_packets():
    assert patient_key("Dana  MORENO") == patient_key("dana moreno")
    assert doctor_key("Dr. Priya Shah, MD") == doctor_key("Priya Shah")
    assert doctor_key("") is None and patient_key(None) is None


def test_a_rejected_medication_leaves_its_doctor(sample_extractions):
    by_id, _destination = sample_extractions
    extraction = by_id["case-hale-htn"].model_copy(deep=True)
    for medication in extraction.medications:
        medication.medication_name.human_status = "rejected"
    doctors = people(extraction)["doctors"]
    # The requesting provider is still written on the packet, with no orders.
    assert [len(doctor["medication_ids"]) for doctor in doctors] == [0]


def test_the_list_and_the_case_carry_the_connections(tmp_path):
    client = _client(tmp_path)
    row = client.get("/api/cases").json()["cases"][0]
    assert set(row["patient"]) == {
        "key", "name_key", "name", "date_of_birth", "record_number", "check", "decided",
        "read",
    }  # fmt: skip
    assert set(row["insurance"]) == {"insurer", "claim_number", "ready", "held", "complete"}
    assert isinstance(row["doctors"], list)
    detail = client.get(f"/api/cases/{row['case_id']}").json()
    assert set(detail["people"]) == {"patient", "doctors", "insurance", "pharmacy"}
