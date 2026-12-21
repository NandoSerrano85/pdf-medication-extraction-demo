"""Packet check: copies, almost-copies, another patient's page, missing records.

Several tests reproduce failures a legal nurse consulting firm reported in
other tools: the same note produced four times and not caught, mislabeled
pages, and a medication administration record that was never sent.
"""

from pathlib import Path

from fastapi.testclient import TestClient
from reportlab.pdfgen import canvas

from medextract.api import create_app
from medextract.history import build_history
from medextract.packet import check_packet, check_pages
from medextract.pipeline import extract_pdf, write_outputs
from test_api_and_llm import sign_in

NOTE = [
    "Clinic note",
    "Patient: Lena Chen",
    "Date of service: March 9, 2026",
    "Ordering provider: Dr. Omar Haddad",
    "Tramadol 50 mg by mouth every 6 hours as needed.",
    "Meloxicam 15 mg by mouth once daily.",
    "Return in three weeks.",
]


def _text(lines: list[str]) -> str:
    return "\n".join(lines)


def test_the_same_note_four_times_is_read_once(sample_extractions):
    by_id, destination = sample_extractions
    extraction = by_id["dupes-chen-knee"]
    packet = check_packet(extraction)
    # The original, two faxes with different headers and stamps, and a scan.
    assert packet["copy_groups"] == [{"page": 2, "copies": [3, 4, 5]}]
    assert packet["page_count"] == 7
    assert packet["unique_pages"] == 4
    # None of the three is a byte-for-byte copy, which is why simple matching misses them.
    assert [item["exact"] for item in packet["copies"]] == [False, False, False]
    assert any("FAX" in line for line in packet["copies"][0]["added"])
    assert {page.kind for page in extraction.pages} == {"text", "ocr"}

    # Each order from the note is one row, and the copies are still pages.
    names = [med.medication_name.normalized for med in extraction.medications]
    assert names.count("meloxicam") == 1
    assert names.count("cyclobenzaprine") == 1
    assert extraction.page_count == 7
    assert any("read once" in warning for warning in extraction.warnings)
    assert (destination / "dupes-chen-knee" / "packet.json").is_file()

    # A copy is not a second sighting in the medication history.
    meloxicam = next(
        drug for drug in build_history(extraction)["drugs"] if drug["name"] == "meloxicam"
    )
    assert [also["page"] for also in meloxicam["events"][0]["also"]] == [6]


def test_an_amended_copy_is_not_thrown_away_as_a_duplicate(sample_extractions):
    by_id, _destination = sample_extractions
    extraction = by_id["dupes-chen-knee"]
    packet = check_packet(extraction)
    assert 6 not in {item["page"] for item in packet["copies"]}
    near = packet["near"][0]
    assert (near["page"], near["like"]) == (6, 2)
    assert any("Tramadol 100 mg" in line for line in near["differs"])
    doses = {
        med.dose.normalized
        for med in extraction.medications
        if med.medication_name.normalized == "tramadol"
    }
    assert doses == {"50 mg", "100 mg"}


def test_a_page_for_another_patient_is_flagged_with_its_medications(sample_extractions):
    by_id, _destination = sample_extractions
    extraction = by_id["dupes-chen-knee"]
    packet = check_packet(extraction)
    assert packet["patient"] == "Lena Chen"
    assert [(item["page"], item["name"]) for item in packet["other_patient"]] == [
        (7, "Leon Chenoweth")
    ]
    warfarin = next(
        med for med in extraction.medications if med.medication_name.normalized == "warfarin"
    )
    assert warfarin.review_required
    assert any("Leon Chenoweth" in reason for reason in warfarin.medication_name.reasons)
    line = next(drug for drug in build_history(extraction)["drugs"] if drug["name"] == "warfarin")
    assert line["needs_check"]


def test_a_record_that_was_never_sent_is_reported(sample_extractions):
    by_id, _destination = sample_extractions
    missing = check_packet(by_id["dupes-chen-knee"])["missing"]
    assert len(missing) == 1
    assert missing[0]["page"] == 1
    assert "medication administration record" in missing[0]["reason"]
    assert "attached" in missing[0]["source_text"]


def test_other_sample_packets_raise_nothing(sample_extractions):
    by_id, _destination = sample_extractions
    for case_id, extraction in by_id.items():
        if case_id == "dupes-chen-knee":
            continue
        packet = check_packet(extraction)
        assert packet["copies"] == [], case_id
        assert packet["near"] == [], case_id
        assert packet["other_patient"] == [], case_id
        # "See the pharmacy printout" is fine when the printout is in the packet.
        assert packet["missing"] == [], case_id


def test_a_stamp_and_a_page_counter_do_not_hide_a_copy():
    stamped = ["RECEIVED MAR 13 2026 CLAIMS INTAKE", *NOTE, "Page 3 of 9"]
    result = check_pages([(1, _text([*NOTE, "Page 1 of 9"])), (2, _text(stamped))])
    assert result["copies"] == [
        {"page": 2, "copy_of": 1, "exact": False, "added": ["RECEIVED MAR 13 2026 CLAIMS INTAKE"]}
    ]


def test_scanning_errors_do_not_hide_a_copy_but_a_changed_number_does():
    misread = [line.replace("Meloxicam", "Meloxlcam").replace("weeks", "wecks") for line in NOTE]
    assert check_pages([(1, _text(NOTE)), (2, _text(misread))])["copies"]
    changed = [line.replace("50 mg", "500 mg") for line in NOTE]
    result = check_pages([(1, _text(NOTE)), (2, _text(changed))])
    assert result["copies"] == []
    assert result["near"][0]["differs"] == ["Tramadol 500 mg by mouth every 6 hours as needed."]


def test_two_different_visits_on_the_same_form_are_not_copies():
    later = [
        "Clinic note",
        "Patient: Lena Chen",
        "Date of service: April 2, 2026",
        "Ordering provider: Dr. Omar Haddad",
        "Gabapentin 300 mg by mouth three times daily.",
        "Knee is improving. Stop physical therapy.",
        "Return as needed.",
    ]
    result = check_pages([(1, _text(NOTE)), (2, _text(later))])
    assert result["copies"] == []
    assert result["near"] == []


def test_printed_page_numbers_with_a_gap_are_reported():
    pages = [
        (1, "Discharge summary\nPatient: Lena Chen\nPage 1 of 4"),
        (2, "Hospital course\nPatient: Lena Chen\nPage 2 of 4"),
        (3, "Follow-up\nPatient: Lena Chen\nPage 4 of 4"),
    ]
    missing = check_pages(pages)["missing"]
    assert len(missing) == 1
    assert "printed page 3 is not in the packet" in missing[0]["reason"]


def test_packet_check_is_served_with_the_case(tmp_path: Path):
    pdf = tmp_path / "samples" / "p.pdf"
    pdf.parent.mkdir(parents=True)
    sheet = canvas.Canvas(str(pdf), pagesize=(612, 792))
    for extra in ([], ["FAX 03/12/2026 09:14 PAGE 02/02"]):
        sheet.setFont("Times-Roman", 11)
        y = 720
        for line in ["SYNTHETIC FICTIONAL DOCUMENT — NOT A REAL PATIENT", *extra, *NOTE]:
            sheet.drawString(48, y, line)
            y -= 16
        sheet.showPage()
    sheet.save()
    extraction = extract_pdf(pdf, provider="offline", case_id="p")
    write_outputs(extraction, tmp_path / "outputs")
    client = sign_in(
        TestClient(
            create_app(
                root=tmp_path,
                outputs=tmp_path / "outputs",
                reviews=tmp_path / "review",
                samples=tmp_path / "samples",
                inbox=tmp_path / "inbox",
            )
        ),
        "adjuster",
    )
    packet = client.get("/api/cases/p").json()["packet"]
    assert packet["copy_groups"] == [{"page": 1, "copies": [2]}]
    # The copy can still be opened.
    assert client.get("/api/cases/p/pages/2.png").status_code == 200
