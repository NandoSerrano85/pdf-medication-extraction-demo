"""The costs that grow with use stay flat: one OCR pass per page, tail-only log reads."""

import json

import pymupdf
import pytest

from medextract import pdftext
from medextract.auth import access_log_path, log_access, read_access_log
from medextract.paths import lines_from_end, samples_dir
from medextract.review import audit_path, read_audit


def _count_tesseract_runs(monkeypatch) -> list[int]:
    runs: list[int] = []
    real = pdftext._run_tesseract

    def counted(image):
        runs.append(len(image))
        return real(image)

    monkeypatch.setattr(pdftext, "_run_tesseract", counted)
    return runs


def test_reading_a_scan_writes_no_temporary_file(tmp_path, monkeypatch):
    """The page image and its text hold patient data. Neither may touch the
    disk on the way through Tesseract."""

    import tempfile

    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setenv("TMPDIR", str(scratch))
    monkeypatch.setattr(tempfile, "tempdir", None)
    seen: list[str] = []
    real = pdftext._run_tesseract

    def watched(image):
        output = real(image)
        seen.extend(path.name for path in scratch.rglob("*"))
        return output

    monkeypatch.setattr(pdftext, "_run_tesseract", watched)
    pages = pdftext.read_pdf(samples_dir() / "case-singh-scan.pdf")
    assert [page.kind for page in pages] == ["ocr", "ocr", "ocr"]
    assert all(page.text.strip() and page.words for page in pages)
    assert seen == [] and list(scratch.rglob("*")) == []


def test_text_and_word_table_are_told_apart_in_either_order():
    columns = "level page_num block_num par_num line_num word_num left top width height conf text"
    header = columns.replace(" ", "\t")
    row = "5\t1\t1\t1\t1\t1\t10\t10\t50\t12\t96.5\tLisinopril"
    text = "Lisinopril 10 mg\nlevel of pain: 3\n\x0c"
    table = f"{header}\n{row}\n"
    assert pdftext._split_tesseract_output(table + text) == (text, table)
    assert pdftext._split_tesseract_output(text + table) == (text, table)
    with pytest.raises(RuntimeError):
        pdftext._split_tesseract_output(text)


def test_each_scanned_page_is_recognized_once(monkeypatch):
    runs = _count_tesseract_runs(monkeypatch)
    pages = pdftext.read_pdf(samples_dir() / "case-singh-scan.pdf")
    scanned = [page for page in pages if page.kind == "ocr"]
    assert len(scanned) == 3
    assert len(runs) == len(scanned)
    # One run still yields both the text and the word boxes.
    assert all(page.text and page.words for page in scanned)


def test_parallel_ocr_matches_one_page_at_a_time(monkeypatch):
    pdf = samples_dir() / "case-singh-scan.pdf"
    monkeypatch.setenv("MEDEXTRACT_OCR_WORKERS", "1")
    assert pdftext.ocr_workers() == 1
    one_at_a_time = pdftext.read_pdf(pdf)
    monkeypatch.setenv("MEDEXTRACT_OCR_WORKERS", "3")
    together = pdftext.read_pdf(pdf)
    assert together == one_at_a_time
    assert [page.number for page in together] == [1, 2, 3]


def test_ocr_matches_the_two_call_reference():
    """The single run returns what the separate text and box calls return."""

    import pytesseract

    document = pymupdf.open(samples_dir() / "case-vega-copd.pdf")
    try:
        page = next(p for p in document if not p.get_text("text").strip())
        image = pdftext._page_image(page, dpi=200).convert("L")
    finally:
        document.close()
    text, data = pdftext._tesseract_text_and_boxes(image)
    assert text == pytesseract.image_to_string(image, lang="eng", config="--psm 6")
    assert data == pytesseract.image_to_data(
        image, lang="eng", config="--psm 6", output_type=pytesseract.Output.DICT
    )


@pytest.mark.parametrize("chunk_size", [1, 3, 7, 64 * 1024])
def test_lines_from_end_handles_lines_split_across_chunks(tmp_path, chunk_size):
    path = tmp_path / "log.jsonl"
    lines = ["first", "", "a much longer second line", "ünïcode", "last"]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert list(lines_from_end(path, chunk_size=chunk_size)) == ["", *reversed(lines)]


def test_lines_from_end_on_an_empty_file(tmp_path):
    path = tmp_path / "empty.jsonl"
    path.write_text("", encoding="utf-8")
    assert [line for line in lines_from_end(path) if line] == []


def _audit_line(case_id: str, number: int) -> str:
    return json.dumps(
        {
            "id": f"event-{case_id}-{number}",
            "ts": "2026-01-01T00:00:00+00:00",
            "reviewer": "nurse",
            "case_id": case_id,
            "medication_id": None,
            "field": None,
            "action": "reset",
        }
    )


def test_audit_returns_the_newest_events_for_one_case_in_order(tmp_path):
    lines = []
    for number in range(120):
        lines.append(_audit_line("case-a", number))
        lines.append(_audit_line("case-b", number))
    lines.insert(50, '{"id": "torn')
    audit_path(tmp_path).write_text("\n".join(lines) + "\n", encoding="utf-8")

    events = read_audit("case-a", reviews=tmp_path, limit=50)
    assert [event.id for event in events] == [f"event-case-a-{n}" for n in range(70, 120)]
    assert len(read_audit("case-b", reviews=tmp_path, limit=500)) == 120
    assert read_audit("case-c", reviews=tmp_path) == []
    everything = read_audit(reviews=tmp_path, limit=10)
    assert [event.id for event in everything][-1] == "event-case-b-119"
    assert len(everything) == 10


def test_audit_does_not_match_a_case_id_inside_another_field(tmp_path):
    # "case-a" appears in case-b's event id, so the quick text test must not
    # be the only check.
    line = json.loads(_audit_line("case-b", 1))
    line["id"] = "case-a"
    audit_path(tmp_path).write_text(json.dumps(line) + "\n", encoding="utf-8")
    assert read_audit("case-a", reviews=tmp_path) == []


def test_access_log_returns_the_newest_entries_in_order(tmp_path):
    for number in range(30):
        log_access(tmp_path, action="view_case", username="nurse", case_id=f"case-{number}")
    with access_log_path(tmp_path).open("a", encoding="utf-8") as handle:
        handle.write("not json\n")
    entries = read_access_log(tmp_path, limit=5)
    assert [entry["case_id"] for entry in entries] == [f"case-{n}" for n in range(25, 30)]
    assert len(read_access_log(tmp_path)) == 30


def test_schema_is_checked_once_and_still_rejects_bad_output(tmp_path):
    import jsonschema

    from medextract import pipeline
    from test_api_and_llm import write_mini_pdf

    pdf = tmp_path / "mini-case.pdf"
    write_mini_pdf(pdf)
    pipeline._schema_validator.cache_clear()
    extraction = pipeline.extract_pdf(pdf, provider="offline", case_id="mini-case")
    pipeline.extract_pdf(pdf, provider="offline", case_id="mini-case")
    info = pipeline._schema_validator.cache_info()
    assert (info.misses, info.hits) == (1, 1)

    broken = extraction.model_copy(update={"mode": "not-a-mode"})
    with pytest.raises(jsonschema.ValidationError):
        pipeline.validate_against_schema(broken)
