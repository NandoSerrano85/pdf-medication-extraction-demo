import json
import shutil

import pymupdf
from PIL import Image, ImageDraw, ImageFont

from medextract.api import create_app
from medextract.evalscore import evaluate
from medextract.handwriting import closest_drug_name, tidy_line
from medextract.paths import samples_dir
from medextract.pdftext import read_pdf
from medextract.pipeline import HANDWRITING_REASON, extract_folder, extract_pdf, write_outputs
from test_api_and_llm import sign_in

HAND_CASES = ("hand-reyes-note", "hand-brandt-rx", "hand-quinn-cursive")


def test_tidy_line_repairs_lookalikes_and_says_what_it_changed():
    line, notes = tidy_line("Lisincpril IO mq p0 B1D")
    assert line == "Lisinopril 10 mg PO BID"
    assert "read 'Lisincpril' as 'Lisinopril'" in notes
    assert "read 'IO' as '10'" in notes
    assert "read 'mq' as 'mg'" in notes

    assert tidy_line("Metformin 5OO mg POBID")[0] == "Metformin 500 mg PO BID"
    assert tidy_line("Amlodipine5 mg daily")[0] == "Amlodipine 5 mg daily"


def test_tidy_line_leaves_ordinary_words_and_real_units_alone():
    for line in (
        "IO access placed in the left leg",
        "Give 5 cc now",
        "Follow up every morning 8 am",
        "Hello 5 times a week",
    ):
        assert tidy_line(line) == (line, [])


def test_closest_drug_name_does_not_guess():
    assert closest_drug_name("Motformin") == "Metformin"
    assert closest_drug_name("metformin") is None  # already right
    assert closest_drug_name("morning") is None
    assert closest_drug_name("Wanfakin") is None  # too far to be sure


def test_printed_scan_is_not_taken_for_handwriting():
    pages = read_pdf(samples_dir() / "case-singh-scan.pdf")
    assert [page.kind for page in pages] == ["ocr", "ocr", "ocr"]


def test_handwritten_page_is_read_and_every_value_goes_to_a_person(sample_extractions):
    by_id, _destination = sample_extractions
    reyes = by_id["hand-reyes-note"]
    assert [page.kind for page in reyes.pages] == ["text", "handwriting"]
    names = {med.medication_name.normalized for med in reyes.medications}
    assert names == {"metformin", "lisinopril", "atorvastatin"}
    assert "ibuprofen" not in names  # written as stopped
    for medication in reyes.medications:
        assert medication.review_required is True
        for field in ("medication_name", "dose"):
            value = medication.field(field)
            assert value.page == 2
            assert value.validation_status == "needs_review"
            assert HANDWRITING_REASON in value.reasons
    # The reader's spelling repair is shown to the reviewer, not hidden.
    assert any("Metformin" in warning for warning in reyes.warnings)


def test_no_value_from_any_handwritten_sample_is_accepted_unseen(sample_extractions):
    by_id, _destination = sample_extractions
    for case_id in HAND_CASES:
        extraction = by_id[case_id]
        handwritten = {page.page for page in extraction.pages if page.kind == "handwriting"}
        assert handwritten
        assert extraction.medications
        for medication in extraction.medications:
            for field in ("medication_name", "dose", "frequency", "start_date", "prescriber"):
                value = medication.field(field)
                if value.page in handwritten:
                    assert value.validation_status == "needs_review"


def test_a_misread_part_of_an_order_surfaces_as_an_incomplete_order(sample_extractions):
    from medextract.clinical import evaluate_rules

    by_id, _destination = sample_extractions
    quinn = by_id["hand-quinn-cursive"]
    # The cursive start dates come out as "516/2025", which is not a date. The
    # value is left empty and the rule for incomplete orders picks it up.
    assert all(med.start_date.normalized is None for med in quinn.medications)
    flags = [
        item
        for item in evaluate_rules(quinn)["findings"]
        if item["status"] == "flag" and item["rule_id"] == "MED-005"
    ]
    assert len(flags) == len(quinn.medications)


def test_photo_file_is_a_case_with_a_page_image_and_highlight(tmp_path, sample_extractions):
    by_id, destination = sample_extractions
    brandt = by_id["hand-brandt-rx"]
    assert brandt.source_file == "hand-brandt-rx.png"
    assert brandt.page_count == 1
    assert {med.medication_name.normalized for med in brandt.medications} == {
        "amlodipine",
        "levothyroxine",
    }
    app = create_app(
        root=tmp_path,
        outputs=destination,
        reviews=tmp_path / "review",
        inbox=tmp_path / "inbox",
    )
    from fastapi.testclient import TestClient

    client = sign_in(TestClient(app), "nurse")
    image = client.get("/api/cases/hand-brandt-rx/pages/1.png")
    assert image.status_code == 200
    assert image.content[:8] == b"\x89PNG\r\n\x1a\n"
    found = client.get(
        "/api/cases/hand-brandt-rx/locate",
        params={"page": 1, "q": "Levothyroxine 75 mcg every morning"},
    )
    assert found.status_code == 200
    rects = found.json()["rects"]
    assert rects
    assert all(0 <= rect["x"] <= 1 and 0 <= rect["y"] <= 1 for rect in rects)


def test_folder_drop_takes_a_photo_of_a_note(tmp_path):
    folder = tmp_path / "drop"
    folder.mkdir()
    shutil.copyfile(samples_dir() / "hand-brandt-rx.png", folder / "Clinic Photo 1.png")
    (folder / "notes.txt").write_text("not a document", encoding="utf-8")
    done, failed = extract_folder(
        folder, provider="offline", destination=tmp_path / "outputs", inbox=tmp_path / "inbox"
    )
    assert failed == []
    assert [item.case_id for item in done] == ["clinic-photo-1"]
    assert (tmp_path / "inbox" / "Clinic Photo 1.png").is_file()
    assert done[0].pages[0].kind == "handwriting"


def test_large_photo_is_scaled_down_not_rendered_huge(tmp_path):
    photo = tmp_path / "big.png"
    image = Image.new("RGB", (4000, 3000), (250, 250, 245))
    font = ImageFont.load_default(size=90)
    ImageDraw.Draw(image).text((200, 300), "Lisinopril 10 mg once daily", font=font, fill=(0, 0, 0))
    image.save(photo)
    extraction = extract_pdf(photo, provider="offline", case_id="big")
    write_outputs(extraction, tmp_path / "outputs")
    from medextract.pdftext import render_page_png

    blob = render_page_png(photo, 1, zoom=1.8)
    shown = pymupdf.open(stream=blob, filetype="png")
    try:
        assert max(shown[0].rect.width, shown[0].rect.height) <= 2400
    finally:
        shown.close()
    assert [med.medication_name.normalized for med in extraction.medications] == ["lisinopril"]


def test_handwritten_set_is_scored_apart_from_the_core_numbers(sample_extractions):
    _by_id, destination = sample_extractions
    report = evaluate(output_root=destination)
    hand = report["other_sets"]["handwritten"]
    assert hand["case_count"] == 3
    assert {case["case_id"] for case in hand["cases"]} == set(HAND_CASES)
    # The core packets have no handwriting, so their numbers cannot move.
    assert report["by_kind"]["handwritten"]["medication"]["f1"] is None
    assert hand["overall"]["medication"]["recall"] >= 0.7
    # Cursive is where the reader fails, and the report says so.
    misses = [case for case in hand["cases"] if case["case_id"] == "hand-quinn-cursive"]
    assert misses[0]["errors"]


def test_ground_truth_marks_the_handwritten_rows():
    from medextract.paths import ground_truth_dir

    for case_id in HAND_CASES:
        truth = json.loads((ground_truth_dir() / f"{case_id}.json").read_text(encoding="utf-8"))
        assert truth["medications"]
        assert all(row["source_kind"] == "handwritten" for row in truth["medications"])


def test_an_unreadable_line_is_reported_not_dropped_in_silence(monkeypatch):
    from types import SimpleNamespace

    import numpy

    from medextract import handwriting

    def box(top):
        return numpy.array([[10, top], [300, top], [300, top + 30], [10, top + 30]])

    result = SimpleNamespace(
        boxes=[box(10), box(60)],
        txts=("Lisinopril 10 mg daily", "x7 Q.. z"),
        scores=(0.97, 0.31),
    )
    monkeypatch.setattr(handwriting, "_engine", lambda: lambda image: result)
    read = handwriting.read_handwriting(Image.new("RGB", (400, 200), "white"))
    assert read.text == "Lisinopril 10 mg daily"
    assert any("1 line could not be read" in note for note in read.notes)
