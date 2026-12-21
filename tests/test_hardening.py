"""Behaviour under load and hostile input: torn files, slow regexes, bad pages."""

import json
import threading
import time
from types import SimpleNamespace

import pytest

from medextract import llm
from medextract.normalize import normalize_dose
from medextract.pipeline import extract_pdf, write_outputs
from medextract.review import apply_decision, audit_path, load_for_review, read_audit
from test_api_and_llm import _client, write_mini_pdf


def test_dose_regex_stays_fast_on_long_digit_runs():
    start = time.perf_counter()
    assert normalize_dose("1" * 50_000) is None
    assert time.perf_counter() - start < 1.0
    # Same answers as before for real doses.
    assert normalize_dose("Hydrocodone 10/325 mg") == "10/325 mg"
    assert normalize_dose("1.5 mg") == "1.5 mg"
    assert normalize_dose("500mcg") == "500 mcg"


def test_reads_never_see_a_half_written_review(tmp_path):
    pdf = tmp_path / "mini-case.pdf"
    write_mini_pdf(pdf)
    outputs, reviews = tmp_path / "outputs", tmp_path / "review"
    write_outputs(extract_pdf(pdf, provider="offline", case_id="mini-case"), outputs)
    med_id = load_for_review("mini-case", outputs=outputs, reviews=reviews)[0].medications[0].id

    errors: list[Exception] = []
    done = threading.Event()

    def writer():
        try:
            for _ in range(150):
                apply_decision(
                    "mini-case", medication_id=med_id, field="dose", action="approve",
                    value=None, page=None, reviewer="r", outputs=outputs, reviews=reviews,
                )
        finally:
            done.set()

    def reader():
        while not done.is_set():
            try:
                load_for_review("mini-case", outputs=outputs, reviews=reviews)
                read_audit("mini-case", reviews=reviews)
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

    threads = [threading.Thread(target=writer)]
    threads += [threading.Thread(target=reader) for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []


def test_a_torn_audit_line_does_not_break_the_case(tmp_path):
    client = _client(tmp_path)
    med_id = client.get("/api/cases/mini-case").json()["extraction"]["medications"][0]["id"]
    client.post(
        "/api/cases/mini-case/decisions",
        json={"medication_id": med_id, "field": "dose", "action": "approve"},
    )
    with audit_path(tmp_path / "review").open("a", encoding="utf-8") as handle:
        handle.write('{"id": "half-writ')
    response = client.get("/api/cases/mini-case")
    assert response.status_code == 200
    assert len(response.json()["audit"]) == 1


def test_locate_rejects_pages_outside_the_document(tmp_path):
    client = _client(tmp_path)
    for page in (0, 999):
        response = client.post("/api/cases/mini-case/locate", json={"page": page, "q": "Lisinopril"}
        )
        assert response.status_code == 404


def test_oversized_inputs_are_rejected(tmp_path):
    client = _client(tmp_path)
    med_id = client.get("/api/cases/mini-case").json()["extraction"]["medications"][0]["id"]
    edit = client.post(
        "/api/cases/mini-case/decisions",
        json={"medication_id": med_id, "field": "dose", "action": "edit", "value": "1" * 5000},
    )
    assert edit.status_code == 422
    locate = client.post("/api/cases/mini-case/locate", json={"page": 1, "q": "x" * 5000})
    assert locate.status_code == 422


@pytest.mark.parametrize("stop_reason", ["max_tokens", "refusal"])
def test_incomplete_anthropic_output_raises(monkeypatch, stop_reason):
    message = SimpleNamespace(
        content=[SimpleNamespace(text='{"medications": [{"medication_name": "Lisin')],
        stop_reason=stop_reason,
        usage=SimpleNamespace(input_tokens=10, output_tokens=4096),
    )
    fake = SimpleNamespace(messages=SimpleNamespace(create=lambda **_: message))
    monkeypatch.setattr("anthropic.Anthropic", lambda: fake)
    with pytest.raises(RuntimeError, match=stop_reason):
        llm.call_anthropic("prompt")


def test_a_human_decision_clears_the_review_flag(tmp_path, monkeypatch):
    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    (fixtures / "mini-case.json").write_text(
        json.dumps(
            {
                "medications": [
                    {
                        "medication_name": "Lisinopril",
                        "dose": "10 mg",
                        "frequency": "once daily",
                        "start_date": None,
                        "prescriber": None,
                        "source_page": 1,
                        "source_text": "Lisinopril 10 mg by mouth once daily",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("MEDEXTRACT_FIXTURES", str(fixtures))
    client = _client(tmp_path)

    def state():
        med = client.get("/api/cases/mini-case").json()["extraction"]["medications"][0]
        count = client.get("/api/cases").json()["cases"][0]["needs_review"]
        return med, count

    med, count = state()
    assert med["review_required"] is True and count == 1

    def decide(field, action):
        body = {"medication_id": med["id"], "field": field, "action": action}
        assert client.post("/api/cases/mini-case/decisions", json=body).status_code == 200

    decide("start_date", "approve")
    med, count = state()
    assert med["start_date"]["review_required"] is False
    assert med["review_required"] is True and count == 1  # prescriber still waits

    decide("prescriber", "reject")
    med, count = state()
    assert med["review_required"] is False and count == 0
    # The machine's verdict is kept, so the record shows a person cleared it.
    assert med["validation_status"] == "needs_review"
    assert med["prescriber"]["validation_status"] == "needs_review"

    client.post("/api/cases/mini-case/reset")
    med, count = state()
    assert med["review_required"] is True and count == 1


def test_ocr_words_travel_with_the_extraction(tmp_path, sample_extractions):
    by_id, _destination = sample_extractions
    scan = by_id["case-singh-scan"]
    assert scan.ocr_words
    assert "ocr_words" not in scan.model_dump(mode="json")
    # Extracting a second case in between must not lose or mix up the boxes.
    other = by_id["case-hale-htn"]
    write_outputs(other, tmp_path)
    write_outputs(scan, tmp_path)
    boxes = json.loads((tmp_path / "case-singh-scan" / "ocr_boxes.json").read_text())
    assert boxes["pages"] == scan.ocr_words
    assert not (tmp_path / "case-hale-htn" / "ocr_boxes.json").exists()


def test_a_typed_dose_needs_its_unit(tmp_path):
    client = _client(tmp_path)
    med_id = client.get("/api/cases/mini-case").json()["extraction"]["medications"][0]["id"]

    def type_dose(value):
        return client.post(
            "/api/cases/mini-case/decisions",
            json={"medication_id": med_id, "field": "dose", "action": "edit", "value": value},
        )

    for bare in ("25", " 2.5 ", "1/2"):
        refused = type_dose(bare)
        assert refused.status_code == 400, bare
        assert "unit" in refused.json()["detail"]
    for kept in ("25 mg", "1 tablet", "two puffs"):
        assert type_dose(kept).status_code == 200, kept
