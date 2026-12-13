"""Behaviour under load and hostile input: torn files, slow regexes, bad pages."""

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
        response = client.get(
            "/api/cases/mini-case/locate", params={"page": page, "q": "Lisinopril"}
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
    locate = client.get("/api/cases/mini-case/locate", params={"page": 1, "q": "x" * 5000})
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
