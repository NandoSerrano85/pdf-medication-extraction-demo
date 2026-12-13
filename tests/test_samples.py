import json

import pymupdf

from medextract.evalscore import evaluate
from medextract.paths import samples_dir
from medextract.pdftext import match_word_boxes
from medextract.pipeline import validate_against_schema


def test_committed_scans_have_no_text_layer():
    singh = pymupdf.open(samples_dir() / "case-singh-scan.pdf")
    try:
        assert singh.page_count == 3
        for page in singh:
            letters = sum(1 for char in page.get_text("text") if char.isalnum())
            assert letters < 20
    finally:
        singh.close()

    vega = pymupdf.open(samples_dir() / "case-vega-copd.pdf")
    try:
        assert vega.page_count == 4
        typed = sum(1 for char in vega[0].get_text("text") if char.isalnum())
        scanned = sum(1 for char in vega[3].get_text("text") if char.isalnum())
        assert typed > 40
        assert scanned < 20
    finally:
        vega.close()


def test_offline_pipeline_cites_pages_and_flags_incomplete(sample_extractions):
    by_id, destination = sample_extractions
    hale = by_id["case-hale-htn"]
    names = [med.medication_name.normalized for med in hale.medications]
    assert "chlorthalidone" not in names
    assert "metoprolol" not in names
    assert "lisinopril" in names
    for extraction in by_id.values():
        validate_against_schema(extraction)
        assert extraction.synthetic is True
        assert extraction.mode == "offline"
        assert extraction.usage.hypothetical is True
        assert extraction.usage.token_source == "char_estimate"
        assert extraction.usage.estimated_cost_usd >= 0
        for medication in extraction.medications:
            for field_name in (
                "medication_name",
                "dose",
                "frequency",
                "start_date",
                "prescriber",
            ):
                field = medication.field(field_name)
                if field.validation_status == "accepted":
                    assert field.page is not None
                    assert field.source_text
                    assert field.review_required is False
                if field.raw and field.page is None:
                    assert field.validation_status == "needs_review"

    amlodipine = next(
        med
        for med in hale.medications
        if med.medication_name.normalized == "amlodipine"
    )
    assert "Prescriber" in (amlodipine.source_text or "")
    assert "Return visit" not in (amlodipine.source_text or "")
    lisinopril = next(
        med for med in hale.medications if med.medication_name.normalized == "lisinopril"
    )
    assert "lisinopril" in (lisinopril.source_text or "").lower()
    assert "Cho" in (lisinopril.source_text or "")

    melatonin = next(
        med
        for med in by_id["case-adler-thyroid"].medications
        if med.medication_name.normalized == "melatonin"
    )
    assert melatonin.review_required is True
    assert "start date not found" in melatonin.start_date.reasons
    assert "prescriber not found" in melatonin.prescriber.reasons

    singh = by_id["case-singh-scan"]
    assert all(page.kind == "ocr" for page in singh.pages)
    assert {page.kind for page in by_id["case-vega-copd"].pages} == {"text", "ocr"}
    boxes = json.loads((destination / "case-singh-scan" / "ocr_boxes.json").read_text())
    warfarin = match_word_boxes(boxes["pages"]["2"], "Warfarin 5 mg")
    assert warfarin
    assert min(box["y"] for box in warfarin) < 0.75


def test_eval_on_sample_run_keeps_typed_and_scanned_separate(sample_extractions):
    _by_id, destination = sample_extractions
    report = evaluate(output_root=destination)
    typed = report["by_kind"]["typed"]
    scanned = report["by_kind"]["scanned"]
    assert typed["medication"]["recall"] >= 0.9
    assert typed["fields_micro"]["precision"] == 1
    assert scanned["medication"]["f1"] is not None
    assert report["overall"]["page_citation_accuracy"] == 1
    assert report["cost"]["per_case"]
    assert all(row["hypothetical"] for row in report["cost"]["per_case"])
