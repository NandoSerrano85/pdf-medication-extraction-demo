"""Documents, recordings and extraction files stored encrypted.

With a data key configured, nothing the app writes or keeps is readable on
disk, and every screen still works because files are decrypted in memory.
"""

import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from medextract.api import create_app
from medextract.bootstrap import new_key_line
from medextract.cli import main
from medextract.crypto import SealError
from medextract.paths import is_sealed_file, read_bytes, read_text, samples_dir, seal_in_place
from medextract.pipeline import extract_folder, extract_pdf, load_extraction, write_outputs
from test_api_and_llm import sign_in, write_mini_pdf


@pytest.fixture
def data_key(tmp_path, monkeypatch):
    key_file = tmp_path / "keys" / "data.key"
    key_file.parent.mkdir()
    key_file.write_text(new_key_line("test"), encoding="utf-8")
    monkeypatch.setenv("MEDEXTRACT_DATA_KEY_FILE", str(key_file))
    return key_file


def _files(folder: Path) -> list[Path]:
    return [path for path in folder.rglob("*") if path.is_file()]


def test_every_extraction_file_is_written_encrypted(tmp_path, data_key):
    pdf = tmp_path / "plain" / "mini-case.pdf"
    write_mini_pdf(pdf)
    extraction = extract_pdf(pdf, provider="offline", case_id="mini-case")
    write_outputs(extraction, tmp_path / "outputs")

    files = _files(tmp_path / "outputs")
    assert {path.name for path in files} >= {"extraction.json", "medications.csv", "findings.json"}
    for path in files:
        raw = path.read_bytes()
        assert is_sealed_file(path), path.name
        for word in (b"Lisinopril", b"Elena", b"mini-case", b"medication"):
            assert word not in raw, (path.name, word)
    # Read back through the app's own reader, the content is all there.
    assert load_extraction("mini-case", tmp_path / "outputs") == extraction
    assert "Lisinopril" in read_text(tmp_path / "outputs/mini-case/medications.csv")
    # No half-written or temporary plain copy is left beside them.
    assert not [path for path in files if path.name.startswith(".")]


def test_an_encrypted_file_cannot_stand_in_for_another_case(tmp_path, data_key):
    for case_id in ("case-one", "case-two"):
        pdf = tmp_path / f"{case_id}.pdf"
        write_mini_pdf(pdf)
        write_outputs(extract_pdf(pdf, provider="offline", case_id=case_id), tmp_path / "outputs")
    one = tmp_path / "outputs/case-one/extraction.json"
    two = tmp_path / "outputs/case-two/extraction.json"
    shutil.copyfile(one, two)
    with pytest.raises(SealError):
        load_extraction("case-two", tmp_path / "outputs")
    # A flipped byte is refused too.
    damaged = bytearray(one.read_bytes())
    damaged[-5] ^= 1
    one.write_bytes(bytes(damaged))
    with pytest.raises(SealError):
        load_extraction("case-one", tmp_path / "outputs")


def test_without_the_key_an_encrypted_file_gives_a_clear_error(tmp_path, data_key, monkeypatch):
    target = tmp_path / "note.txt"
    target.write_text("Warfarin 5 mg", encoding="utf-8")
    assert seal_in_place(target) is True
    assert seal_in_place(target) is False
    assert read_text(target) == "Warfarin 5 mg"
    monkeypatch.delenv("MEDEXTRACT_DATA_KEY_FILE")
    with pytest.raises(RuntimeError, match="no data key"):
        read_bytes(target)


def test_a_dropped_document_is_encrypted_and_the_review_screen_still_works(tmp_path, data_key):
    drop = tmp_path / "drop"
    write_mini_pdf(drop / "Clinic Note.pdf")
    inbox, outputs = tmp_path / "inbox", tmp_path / "outputs"
    done, failed = extract_folder(drop, provider="offline", destination=outputs, inbox=inbox)
    assert not failed and [item.case_id for item in done] == ["clinic-note"]

    stored = inbox / "Clinic Note.pdf"
    assert is_sealed_file(stored)
    assert b"%PDF" not in stored.read_bytes() and b"Lisinopril" not in stored.read_bytes()
    assert read_bytes(stored).startswith(b"%PDF")
    assert all(is_sealed_file(path) for path in _files(outputs))

    samples = tmp_path / "samples"
    samples.mkdir()
    (samples / "manifest.json").write_text('{"cases": []}', encoding="utf-8")
    app = create_app(
        root=tmp_path, outputs=outputs, reviews=tmp_path / "review", samples=samples, inbox=inbox
    )
    nurse = sign_in(TestClient(app), "nurse")
    case = nurse.get("/api/cases/clinic-note")
    assert case.status_code == 200, case.text
    medication = case.json()["extraction"]["medications"][0]
    assert medication["medication_name"]["normalized"].lower() == "lisinopril"

    page = nurse.get("/api/cases/clinic-note/pages/1.png")
    assert page.status_code == 200 and page.content.startswith(b"\x89PNG")
    located = nurse.post("/api/cases/clinic-note/locate", json={"page": 1, "q": "Lisinopril 10 mg"}
    )
    assert located.status_code == 200 and located.json()["rects"], located.text

    saved = nurse.post(
        "/api/cases/clinic-note/decisions",
        json={"medication_id": medication["id"], "field": "dose", "action": "edit",
              "value": "20 mg", "page": 1},
    )  # fmt: skip
    assert saved.status_code == 200, saved.text
    # The working copy in the review folder is encrypted as well.
    review_copy = tmp_path / "review" / "clinic-note.json"
    assert is_sealed_file(review_copy) and b"20 mg" not in review_copy.read_bytes()
    assert nurse.get("/api/cases/clinic-note").json()["extraction"]["medications"][0]["dose"][
        "normalized"
    ] == "20 mg"
    undone = nurse.post(
        "/api/cases/clinic-note/decisions",
        json={"medication_id": medication["id"], "field": "dose", "action": "undo"},
    )
    assert undone.status_code == 200, undone.text
    record = nurse.get("/api/cases/clinic-note/record.json")
    assert record.status_code == 200 and "Lisinopril" in record.text


def test_extraction_is_the_same_from_an_encrypted_document(tmp_path, data_key):
    plain = tmp_path / "plain" / "mini-case.pdf"
    write_mini_pdf(plain)
    before = extract_pdf(plain, provider="offline", case_id="mini-case")
    assert seal_in_place(plain)
    after = extract_pdf(plain, provider="offline", case_id="mini-case")
    assert after.model_dump(exclude={"extracted_at"}) == before.model_dump(exclude={"extracted_at"})


def test_an_encrypted_recording_decodes_to_the_same_sound(tmp_path, data_key):
    numpy = pytest.importorskip("numpy")
    pytest.importorskip("av")
    from medextract.voice import audio_digest, decode_audio

    source = samples_dir() / "voice-park-dictation.m4a"
    copy = tmp_path / source.name
    shutil.copyfile(source, copy)
    assert seal_in_place(copy)
    assert audio_digest(copy) == audio_digest(source)
    assert numpy.array_equal(decode_audio(copy), decode_audio(source))


def test_seal_command_encrypts_what_was_stored_before_the_key(tmp_path, monkeypatch, capsys):
    inbox, outputs = tmp_path / "inbox", tmp_path / "outputs"
    write_mini_pdf(inbox / "old-case.pdf")
    write_outputs(extract_pdf(inbox / "old-case.pdf", provider="offline", case_id="old-case"),
                  outputs)  # fmt: skip
    assert json.loads((outputs / "old-case/extraction.json").read_text(encoding="utf-8"))
    monkeypatch.setenv("MEDEXTRACT_INBOX", str(inbox))
    monkeypatch.setenv("MEDEXTRACT_OUTPUT", str(outputs))
    monkeypatch.delenv("MEDEXTRACT_DATA_KEY_FILE", raising=False)
    assert main(["seal"]) == 2

    key_file = tmp_path / "data.key"
    key_file.write_text(new_key_line("test"), encoding="utf-8")
    monkeypatch.setenv("MEDEXTRACT_DATA_KEY_FILE", str(key_file))
    assert main(["seal"]) == 0
    assert "Encrypted" in capsys.readouterr().out
    assert all(is_sealed_file(path) for path in _files(inbox) + _files(outputs))
    assert load_extraction("old-case", outputs).medications
    assert main(["seal"]) == 0
    assert "Encrypted 0 files" in capsys.readouterr().out
