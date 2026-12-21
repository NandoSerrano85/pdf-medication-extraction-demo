"""The folder drop, the messier layouts, and the separately scored sets."""

import json

from fastapi.testclient import TestClient

from medextract.api import create_app
from medextract.evalscore import evaluate
from medextract.pdftext import PageText
from medextract.pipeline import case_id_for, extract_folder
from medextract.rules import extract_rules
from test_api_and_llm import sign_in, write_mini_pdf


def _parse(text: str) -> list[dict]:
    return extract_rules([PageText(number=1, kind="text", text=text)])


def test_case_ids_come_from_any_file_name(tmp_path):
    assert case_id_for(tmp_path / "Case File (2).PDF") == "case-file-2"
    assert case_id_for(tmp_path / "ÜBER__scan.pdf") == "ber-scan"


def test_folder_extraction_keeps_going_past_a_bad_file(tmp_path):
    drop, inbox, outputs = tmp_path / "drop", tmp_path / "inbox", tmp_path / "outputs"
    write_mini_pdf(drop / "Case One.pdf")
    write_mini_pdf(drop / "case_two.pdf")
    (drop / "broken.pdf").write_bytes(b"this is not a pdf")
    (drop / "notes.txt").write_text("ignore me")

    done, failed = extract_folder(drop, provider="offline", destination=outputs, inbox=inbox)

    assert [item.case_id for item in done] == ["case-one", "case-two"]
    assert [name for name, _reason in failed] == ["broken.pdf"]
    assert failed[0][1]
    for case_id in ("case-one", "case-two"):
        folder = outputs / case_id
        assert (folder / "extraction.json").is_file()
        assert (folder / "medications.csv").is_file()
        assert (folder / "findings.json").is_file()
    # Copied in so the review screen can render the pages.
    assert sorted(path.name for path in inbox.iterdir()) == ["Case One.pdf", "case_two.pdf"]
    assert not (outputs / "broken").exists()


def test_folder_extraction_refuses_a_sample_case_id_and_a_repeat(tmp_path):
    drop = tmp_path / "drop"
    write_mini_pdf(drop / "case-hale-htn.pdf")
    write_mini_pdf(drop / "new case.pdf")
    write_mini_pdf(drop / "new-case.pdf")
    done, failed = extract_folder(
        drop, provider="offline", destination=tmp_path / "out", inbox=tmp_path / "inbox"
    )
    assert [item.case_id for item in done] == ["new-case"]
    reasons = dict(failed)
    assert "already used by a sample case" in reasons["case-hale-htn.pdf"]
    assert "Rename" in reasons["new-case.pdf"]


def test_inbox_case_appears_in_the_review_api_once_extracted(tmp_path):
    inbox, outputs = tmp_path / "inbox", tmp_path / "outputs"
    (tmp_path / "samples").mkdir()
    (tmp_path / "samples" / "manifest.json").write_text(json.dumps({"cases": []}))
    write_mini_pdf(inbox / "Dropped Case.pdf")
    client = sign_in(
        TestClient(
            create_app(
                root=tmp_path,
                outputs=outputs,
                reviews=tmp_path / "review",
                samples=tmp_path / "samples",
                inbox=inbox,
            )
        ),
        "nurse",
    )
    assert client.get("/api/cases").json()["cases"] == []

    done, failed = extract_folder(inbox, provider="offline", destination=outputs, inbox=inbox)
    assert len(done) == 1 and failed == []

    listed = client.get("/api/cases").json()["cases"]
    assert [(case["case_id"], case["set"]) for case in listed] == [("dropped-case", "inbox")]
    detail = client.get("/api/cases/dropped-case").json()
    assert detail["extraction"]["medications"][0]["dose"]["normalized"] == "10 mg"
    page = client.get("/api/cases/dropped-case/pages/1.png")
    assert page.status_code == 200 and page.content[:4] == b"\x89PNG"
    located = client.post("/api/cases/dropped-case/locate", json={"page": 1, "q": "Lisinopril"})
    assert located.json()["rects"]


def test_table_cells_on_separate_lines_become_one_row():
    meds = _parse(
        "Medication\nStrength\nDirections\nStarted\nPrescriber\n"
        "Losartan\n50 mg\nonce daily\n02/10/2023\nDr. Priya Shah\n"
        "Gabapentin\n300 mg\nthree times daily\n11/20/2025\nDr. Omar Reyes\n"
    )
    assert [(m["medication_name"], m["dose"], m["start_date"], m["prescriber"]) for m in meds] == [
        ("Losartan", "50 mg", "2023-02-10", "Dr. Priya Shah"),
        ("Gabapentin", "300 mg", "2025-11-20", "Dr. Omar Reyes"),
    ]
    assert meds[1]["frequency"] == "three times daily"


def test_brand_with_generic_in_brackets_uses_the_generic():
    meds = _parse(
        "Lipitor (atorvastatin) 40mg tab — 1 tab PO QHS — start 01/08/2024 — Dr. Luis Ortega"
    )
    assert len(meds) == 1
    assert meds[0]["medication_name"] == "atorvastatin"
    assert meds[0]["frequency"] == "at bedtime"


def test_action_prefixes_are_read_and_stopped_orders_are_dropped():
    meds = _parse(
        "NEW: apixaban 5 mg PO BID, first dose 04/11/2026, Dr. Mira Santos\n"
        "CHANGED: furosemide 80 mg PO daily (was 40 mg), effective 04/11/2026, Dr. Mira Santos\n"
        "STOPPED: aspirin 81 mg daily, replaced by apixaban\n"
        "Celebrex (celecoxib) 200mg — NOT FILLED, prior authorization pending\n"
    )
    assert [(m["medication_name"], m["dose"]) for m in meds] == [
        ("apixaban", "5 mg"),
        ("furosemide", "80 mg"),
    ]


def test_sets_are_scored_apart_and_core_numbers_do_not_move(sample_extractions):
    _by_id, destination = sample_extractions
    report = evaluate(output_root=destination)
    assert report["case_count"] == 5
    assert report["overall"]["exact_match_rate"] >= 0.96
    assert set(report["other_sets"]) == {
        "history",
        "holdout",
        "messy",
        "packet",
    }
    messy = report["other_sets"]["messy"]
    assert messy["case_count"] == 3
    # These three layouts were used to shape the parser, so this is a
    # regression check, not evidence it reads unseen layouts.
    assert messy["overall"]["exact_match_rate"] == 1
    # The held-out packet has no threshold. It only has to be reported.
    holdout = report["other_sets"]["holdout"]
    assert holdout["case_count"] == 1
    assert holdout["overall"]["medication"]["recall"] is not None
