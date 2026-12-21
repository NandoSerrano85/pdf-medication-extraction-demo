"""Getting a file in without it ever being readable where it waits."""

import io
import json
import os
import re
import shutil
import threading
import time

import pytest
from fastapi.testclient import TestClient

from medextract.api import MAX_UPLOAD_BYTES, create_app
from medextract.backup import new_key_pair, seal_stream
from medextract.bootstrap import new_key_line
from medextract.cli import main
from medextract.paths import is_sealed_file, read_bytes
from medextract.pipeline import extract_folder
from test_api_and_llm import sign_in, write_mini_pdf


@pytest.fixture
def data_key(tmp_path, monkeypatch):
    key_file = tmp_path / "keys" / "data.key"
    key_file.parent.mkdir()
    key_file.write_text(new_key_line("test"), encoding="utf-8")
    monkeypatch.setenv("MEDEXTRACT_DATA_KEY_FILE", str(key_file))
    return key_file


def _app(tmp_path):
    samples = tmp_path / "samples"
    samples.mkdir(exist_ok=True)
    (samples / "manifest.json").write_text(
        json.dumps({"cases": [{"case_id": "taken-case", "file": "taken-case.pdf"}]}),
        encoding="utf-8",
    )
    return create_app(
        root=tmp_path, outputs=tmp_path / "outputs", reviews=tmp_path / "review",
        samples=samples, inbox=tmp_path / "inbox",
    )  # fmt: skip


def _pdf_bytes(tmp_path) -> bytes:
    write_mini_pdf(tmp_path / "source" / "note.pdf")
    return (tmp_path / "source" / "note.pdf").read_bytes()


def test_an_uploaded_document_is_stored_encrypted_and_ready_to_review(tmp_path, data_key):
    app, body = _app(tmp_path), _pdf_bytes(tmp_path)
    nurse = sign_in(TestClient(app), "nurse")
    sent = nurse.post("/api/inbox", params={"name": "Clinic Note (1).pdf"}, content=body)
    assert sent.status_code == 200, sent.text
    packet = sent.json()["case_id"]
    # The packet's id is neutral: nothing of the file's name is in it.
    assert re.fullmatch(r"packet-[0-9a-f]{12}", packet) and sent.json()["medication_count"] == 1

    stored = tmp_path / "inbox" / f"{packet}.pdf"
    assert is_sealed_file(stored) and b"%PDF" not in stored.read_bytes()
    # Its line for the case list is worked out now, and kept encrypted too.
    line = tmp_path / "outputs" / packet / "summary.json"
    assert is_sealed_file(line) and b"medication_count" not in line.read_bytes()
    assert read_bytes(stored) == body
    # Nothing readable was left anywhere under the inbox or the outputs.
    for path in [*(tmp_path / "inbox").rglob("*"), *(tmp_path / "outputs").rglob("*")]:
        if path.is_file():
            assert is_sealed_file(path), path

    # No file or folder on disk carries the name either.
    on_disk = [*(tmp_path / "inbox").rglob("*"), *(tmp_path / "outputs").rglob("*")]
    assert not [path for path in on_disk if "note" in path.name.lower()]

    listed = {item["case_id"]: item for item in nurse.get("/api/cases").json()["cases"]}
    # People still see the name the file arrived with, as the title.
    assert listed[packet]["title"] == "Clinic Note (1)"
    case = nurse.get(f"/api/cases/{packet}").json()
    assert case["extraction"]["medications"][0]["medication_name"]["normalized"]
    assert nurse.get(f"/api/cases/{packet}/pages/1.png").status_code == 200

    admin = sign_in(TestClient(app), "admin")
    entries = admin.get("/api/access-log").json()["entries"]
    assert any(e["action"] == "upload" and e["case_id"] == packet for e in entries)
    assert "note" not in json.dumps(entries).lower()


def test_the_file_name_can_travel_in_a_header_instead_of_the_address(tmp_path, data_key):
    app, body = _app(tmp_path), _pdf_bytes(tmp_path)
    nurse = sign_in(TestClient(app), "nurse")
    sent = nurse.post("/api/inbox", headers={"X-File-Name": "Jos%C3%A9%20Note.pdf"}, content=body)
    assert sent.status_code == 200, sent.text
    listed = {item["case_id"]: item for item in nurse.get("/api/cases").json()["cases"]}
    assert listed[sent.json()["case_id"]]["title"] == "José Note"
    # The same name again is refused, however it is sent.
    again = nurse.post("/api/inbox", params={"name": "José Note.pdf"}, content=body)
    assert again.status_code == 409
    assert nurse.post("/api/inbox", content=body).status_code == 422


def test_upload_refuses_what_it_should(tmp_path, data_key):
    app, body = _app(tmp_path), _pdf_bytes(tmp_path)
    nurse = sign_in(TestClient(app), "nurse")

    def send(client, name, content=body):
        return client.post("/api/inbox", params={"name": name}, content=content).status_code

    assert send(TestClient(app), "a.pdf") == 401
    assert send(sign_in(TestClient(app), "admin"), "a.pdf") == 403
    assert send(nurse, "run.exe") == 415
    assert send(nurse, "notes.pdf.html") == 415
    assert send(nurse, "empty.pdf", b"") == 422
    assert send(nurse, "taken-case.pdf") == 409

    # A path in the name cannot place the file outside the inbox.
    sent = nurse.post("/api/inbox", params={"name": "../../etc/Escape.pdf"}, content=body)
    assert sent.status_code == 200
    stored = [path.name for path in (tmp_path / "inbox").iterdir() if path.suffix == ".pdf"]
    assert stored == [f"{sent.json()['case_id']}.pdf"]
    assert send(nurse, "escape.pdf") == 409

    # Not a real PDF: refused with a reason, and nothing is left behind.
    bad = nurse.post("/api/inbox", params={"name": "broken.pdf"}, content=b"not a pdf at all")
    assert bad.status_code == 422 and "could not be read" in bad.json()["detail"]
    # Only the first file and its name note are there.
    assert sorted(path.suffix for path in (tmp_path / "inbox").iterdir()) == [".json", ".pdf"]
    assert len(list((tmp_path / "outputs").iterdir())) == 1

    too_big = nurse.post(
        "/api/inbox", params={"name": "huge.pdf"}, content=b"0" * (MAX_UPLOAD_BYTES + 1)
    )
    assert too_big.status_code == 413
    assert len([p for p in (tmp_path / "inbox").iterdir() if not p.name.startswith(".")]) == 1


def test_upload_works_in_the_plain_demo_too(tmp_path, monkeypatch):
    monkeypatch.delenv("MEDEXTRACT_DATA_KEY_FILE", raising=False)
    app, body = _app(tmp_path), _pdf_bytes(tmp_path)
    adjuster = sign_in(TestClient(app), "adjuster")
    sent = adjuster.post("/api/inbox", params={"name": "demo.pdf"}, content=body)
    assert sent.status_code == 200
    assert (tmp_path / "inbox" / f"{sent.json()['case_id']}.pdf").read_bytes() == body


def test_a_file_locked_by_its_sender_is_never_readable_in_the_drop_folder(
    tmp_path, data_key, monkeypatch, capsys
):
    private, public = new_key_pair()
    (tmp_path / "drop.key").write_text(private, encoding="utf-8")
    (tmp_path / "drop.pub").write_text(public, encoding="utf-8")

    # The sender's side: only the public key, which can lock and not unlock.
    sender = tmp_path / "sender"
    write_mini_pdf(sender / "Referral.pdf")
    original = (sender / "Referral.pdf").read_bytes()
    lock = ["drop-lock", "--to", str(tmp_path / "drop.pub")]
    assert main([*lock, str(sender / "Referral.pdf")]) == 0
    locked = sender / "Referral.pdf.locked"
    assert locked.is_file() and b"%PDF" not in locked.read_bytes()
    assert main([*lock, str(sender / "x.exe")]) == 1

    inbox, outputs = tmp_path / "inbox", tmp_path / "outputs"
    inbox.mkdir()
    shutil.copyfile(locked, inbox / locked.name)
    # A second file locked for some other folder, and one that was damaged.
    other_private, other_public = new_key_pair()
    (tmp_path / "other.pub").write_text(other_public, encoding="utf-8")
    sink = io.BytesIO()
    seal_stream(io.BytesIO(original), sink, tmp_path / "other.pub")
    (inbox / "Stranger.pdf.locked").write_bytes(sink.getvalue())
    (inbox / "Cut.pdf.locked").write_bytes(locked.read_bytes()[:300])

    # Without the private key nothing opens and nothing is lost.
    monkeypatch.delenv("MEDEXTRACT_DROP_KEY_FILE", raising=False)
    done, failed = extract_folder(inbox, provider="offline", destination=outputs, inbox=inbox)
    assert not done and len(failed) == 3 and (inbox / locked.name).is_file()

    monkeypatch.setenv("MEDEXTRACT_DROP_KEY_FILE", str(tmp_path / "drop.key"))
    done, failed = extract_folder(inbox, provider="offline", destination=outputs, inbox=inbox)
    assert [item.case_id for item in done] == ["referral"]
    assert sorted(name for name, _ in failed) == ["Cut.pdf.locked", "Stranger.pdf.locked"]
    assert not (inbox / locked.name).exists()
    stored = inbox / "Referral.pdf"
    assert is_sealed_file(stored) and read_bytes(stored) == original
    # The refused files are still there, still locked, for someone to look at.
    assert (inbox / "Stranger.pdf.locked").is_file() and (inbox / "Cut.pdf.locked").is_file()
    assert other_private


def _wait(client, case_id, timeout=30.0):
    """Ask how a background read is going until it is no longer reading."""

    import time

    until = time.monotonic() + timeout
    while time.monotonic() < until:
        status = client.get(f"/api/inbox/{case_id}").json()
        if status["status"] != "reading":
            return status
        time.sleep(0.05)
    raise AssertionError(f"{case_id} was still being read after {timeout} s")


def test_a_background_upload_answers_at_once_and_is_ready_later(tmp_path, data_key):
    app, body = _app(tmp_path), _pdf_bytes(tmp_path)
    nurse = sign_in(TestClient(app), "nurse")
    sent = nurse.post(
        "/api/inbox", params={"name": "Clinic Note.pdf", "background": 1}, content=body
    )
    assert sent.status_code == 202
    packet = sent.json()["case_id"]
    assert packet.startswith("packet-") and sent.json()["status"] == "reading"
    assert sent.json()["name"] == "Clinic Note.pdf"
    # A 202 means the file is already stored, and stored encrypted.
    stored = tmp_path / "inbox" / f"{packet}.pdf"
    assert stored.is_file() and is_sealed_file(stored)

    assert _wait(nurse, packet)["status"] == "ready"
    listed = {case["case_id"]: case for case in nurse.get("/api/cases").json()["cases"]}
    assert listed[packet]["extracted"] is True and listed[packet]["title"] == "Clinic Note"
    assert nurse.get(f"/api/cases/{packet}").json()["extraction"]["medications"]
    # The note about the read is gone once the case is in the list.
    assert not list((tmp_path / "inbox").glob(".*.reading.json"))
    admin = sign_in(TestClient(app), "admin")
    entries = admin.get("/api/access-log").json()["entries"]
    assert any(e["action"] == "upload" and e["case_id"] == packet for e in entries)


def test_a_background_upload_that_cannot_be_read_says_why_and_can_be_sent_again(
    tmp_path, data_key
):
    app, body = _app(tmp_path), _pdf_bytes(tmp_path)
    nurse = sign_in(TestClient(app), "nurse")
    bad = nurse.post(
        "/api/inbox", params={"name": "broken.pdf", "background": 1}, content=b"not a pdf"
    )
    assert bad.status_code == 202
    packet = bad.json()["case_id"]
    status = _wait(nurse, packet)
    assert status["status"] == "failed" and status["name"] == "broken.pdf"
    assert status["detail"].startswith("This file could not be read")
    # Nothing readable or half-read is left behind, and the case is not listed.
    left = [path.name for path in (tmp_path / "inbox").iterdir()]
    assert left == [f".{packet}.reading.json"]
    assert packet not in {c["case_id"] for c in nurse.get("/api/cases").json()["cases"]}
    admin = sign_in(TestClient(app), "admin")
    entries = admin.get("/api/access-log").json()["entries"]
    assert any(e["action"] == "upload_failed" and e["case_id"] == packet for e in entries)
    # The same name can be sent again.
    again = nurse.post("/api/inbox", params={"name": "broken.pdf", "background": 1}, content=body)
    assert again.status_code == 202
    assert _wait(nurse, again.json()["case_id"])["status"] == "ready"


def test_background_uploads_are_checked_before_they_are_queued(tmp_path, data_key):
    app, body = _app(tmp_path), _pdf_bytes(tmp_path)
    nurse = sign_in(TestClient(app), "nurse")

    def send(name, content):
        return nurse.post("/api/inbox", params={"background": 1, "name": name}, content=content)

    assert send("a.exe", body).status_code == 415
    assert send("e.pdf", b"").status_code == 422
    assert nurse.get("/api/inbox/never-sent").status_code == 404
    admin = sign_in(TestClient(app), "admin")
    assert admin.get("/api/inbox/never-sent").status_code == 403


def test_a_file_left_by_a_stopped_server_is_read_by_the_next_one(tmp_path, data_key):
    from medextract import uploads
    from medextract.paths import write_bytes_atomic

    inbox = tmp_path / "inbox"
    inbox.mkdir()
    pdf = tmp_path / "source.pdf"
    write_mini_pdf(pdf)
    write_bytes_atomic(inbox / "left-behind.pdf", pdf.read_bytes())
    write_bytes_atomic(inbox / "given-up.pdf", pdf.read_bytes())
    note = {
        "case_id": "left-behind", "file": "left-behind.pdf", "by": "nurse",
        "status": "reading", "started": "2026-12-17T00:00:00+00:00", "pid": 2**30,
    }  # fmt: skip
    uploads.note_path(inbox, "left-behind").write_text(json.dumps(note), encoding="utf-8")
    # Its file is gone, so there is nothing to read again.
    lost = {**note, "case_id": "lost", "file": "lost.pdf"}
    uploads.note_path(inbox, "lost").write_text(json.dumps(lost), encoding="utf-8")
    # Picked up twice already: the file itself may be what stops the server.
    twice = {**note, "case_id": "given-up", "file": "given-up.pdf", "resumes": 2}
    uploads.note_path(inbox, "given-up").write_text(json.dumps(twice), encoding="utf-8")
    # A read that belongs to a live process is left alone.
    mine = {**note, "case_id": "still-going", "file": "still-going.pdf", "pid": os.getpid()}
    uploads.note_path(inbox, "still-going").write_text(json.dumps(mine), encoding="utf-8")

    app = _app(tmp_path)
    with TestClient(app) as started:
        nurse = sign_in(started, "nurse")
        assert _wait(nurse, "left-behind")["status"] == "ready"
        assert nurse.get("/api/cases/left-behind").status_code == 200
        for case_id in ("lost", "given-up"):
            status = nurse.get(f"/api/inbox/{case_id}").json()
            assert status["status"] == "failed" and status["detail"] == uploads.STOPPED
        assert not (inbox / "given-up.pdf").exists()
        assert nurse.get("/api/inbox/still-going").json()["status"] == "reading"


def test_files_still_waiting_when_the_server_stops_are_kept(tmp_path, data_key):
    from medextract import uploads

    hold = threading.Event()
    queue = uploads.ReadQueue(tmp_path, kind="thread")
    queue._executor().submit(hold.wait)
    (tmp_path / "queued.pdf").write_bytes(b"x")
    ended: list = []
    queue.start(
        case_id="queued", file="queued.pdf", by="nurse", outputs=tmp_path / "out",
        failed=lambda: ended.append("failed"), done=ended.append,
    )  # fmt: skip
    queue.close(wait=False)
    hold.set()
    assert ended == []
    assert (tmp_path / "queued.pdf").exists()
    assert uploads.read_note(tmp_path, "queued")["status"] == "reading"


def test_the_list_of_waiting_uploads_shows_a_read_in_progress_and_a_failure(tmp_path, data_key):
    from medextract import uploads

    inbox = tmp_path / "inbox"
    inbox.mkdir()
    going = {
        "case_id": "long-scan", "file": "long-scan.pdf", "by": "nurse",
        "status": "reading", "started": "2026-12-17T00:00:00+00:00", "pid": os.getpid(),
    }  # fmt: skip
    uploads.note_path(inbox, "long-scan").write_text(json.dumps(going), encoding="utf-8")
    app = _app(tmp_path)
    nurse = sign_in(TestClient(app), "nurse")
    bad = nurse.post(
        "/api/inbox", params={"name": "broken.pdf", "background": 1}, content=b"not a pdf"
    )
    assert bad.status_code == 202
    broken = bad.json()["case_id"]
    assert _wait(nurse, broken)["status"] == "failed"

    listed = nurse.get("/api/inbox").json()["uploads"]
    # A failure comes first: it needs someone, and with many files waiting
    # only the first rows are sent.
    assert [(u["case_id"], u["status"], u["name"]) for u in listed] == [
        (broken, "failed", "broken.pdf"),
        ("long-scan", "reading", "long-scan.pdf"),
    ]
    assert listed[0]["detail"].startswith("This file could not be read")
    assert str(tmp_path) not in listed[0]["detail"]
    # Nothing from inside a file, and no process number, is in the answer.
    assert set(listed[1]) == {
        "case_id", "file", "name", "by", "status", "detail", "started", "ended",
    }  # fmt: skip

    # A failure can be taken off the list. A read still going cannot.
    assert nurse.delete("/api/inbox/long-scan").status_code == 404
    assert nurse.delete(f"/api/inbox/{broken}").status_code == 200
    assert [u["case_id"] for u in nurse.get("/api/inbox").json()["uploads"]] == ["long-scan"]
    admin = sign_in(TestClient(app), "admin")
    assert admin.get("/api/inbox").status_code == 403
    assert admin.delete("/api/inbox/long-scan").status_code == 403


def test_a_finished_upload_leaves_the_waiting_list(tmp_path, data_key):
    app, body = _app(tmp_path), _pdf_bytes(tmp_path)
    nurse = sign_in(TestClient(app), "nurse")
    sent = nurse.post(
        "/api/inbox", params={"name": "Clinic Note.pdf", "background": 1}, content=body
    )
    assert _wait(nurse, sent.json()["case_id"])["status"] == "ready"
    assert nurse.get("/api/inbox").json()["uploads"] == []


def test_many_waiting_files_are_sent_as_a_few_rows_and_a_count(tmp_path, data_key):
    from medextract import uploads

    inbox = tmp_path / "inbox"
    inbox.mkdir()
    for number in range(uploads.ROWS_ON_SCREEN + 40):
        note = {
            "case_id": f"queued-{number:03}", "file": f"queued-{number:03}.pdf", "by": "nurse",
            "status": "reading", "started": f"2026-12-17T00:{number // 60:02}:{number % 60:02}",
            "pid": os.getpid(),
        }  # fmt: skip
        uploads.note_path(inbox, note["case_id"]).write_text(json.dumps(note), encoding="utf-8")
    nurse = sign_in(TestClient(_app(tmp_path)), "nurse")
    answer = nurse.get("/api/inbox").json()
    # A few of the waiting files, oldest first, and a count of the rest, so
    # the packets to work on are not pushed off the screen.
    assert [row["case_id"] for row in answer["uploads"]] == [
        "queued-000", "queued-001", "queued-002",
    ]  # fmt: skip
    assert answer["more"] == uploads.ROWS_ON_SCREEN + 40 - 3
    assert answer["reading"] == uploads.ROWS_ON_SCREEN + 40
    # One that could not be read needs a person, so it is always sent.
    failed = {
        "case_id": "broken", "file": "broken.pdf", "by": "nurse", "status": "failed",
        "detail": "This file could not be read: not a PDF", "started": "2026-12-18T00:00:00",
    }  # fmt: skip
    uploads.note_path(inbox, "broken").write_text(json.dumps(failed), encoding="utf-8")
    assert nurse.get("/api/inbox").json()["uploads"][0]["case_id"] == "broken"


def test_uploads_sent_together_are_read_one_after_another(tmp_path, data_key, monkeypatch):
    from medextract import uploads

    running, most = 0, 0
    lock = threading.Lock()
    real = uploads.read_stored_file

    def watched(*args):
        nonlocal running, most
        with lock:
            running += 1
            most = max(most, running)
        try:
            time.sleep(0.05)
            return real(*args)
        finally:
            with lock:
                running -= 1

    monkeypatch.setattr(uploads, "read_stored_file", watched)
    pdf = tmp_path / "source.pdf"
    write_mini_pdf(pdf)
    app = _app(tmp_path)
    nurse = sign_in(TestClient(app), "nurse")
    answers: list[int] = []

    def send(number: int) -> None:
        answer = nurse.post(
            "/api/inbox", params={"name": f"together-{number}.pdf"}, content=pdf.read_bytes()
        )
        answers.append(answer.status_code)

    threads = [threading.Thread(target=send, args=(number,)) for number in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert answers == [200] * 6
    assert most == 1


def test_a_separate_reader_process_reads_uploads_and_survives_a_bad_file(
    tmp_path, data_key, monkeypatch
):

    monkeypatch.setenv("MEDEXTRACT_READER", "process")
    monkeypatch.setenv("MEDEXTRACT_OUTPUT", str(tmp_path / "outputs"))
    pdf = tmp_path / "source.pdf"
    write_mini_pdf(pdf)
    app = _app(tmp_path)
    assert app.state.read_queue.kind == "process"
    try:
        nurse = sign_in(TestClient(app), "nurse")
        good = nurse.post("/api/inbox", params={"name": "apart.pdf"}, content=pdf.read_bytes())
        assert good.status_code == 200 and good.json()["medication_count"] >= 1
        assert nurse.get(f"/api/cases/{good.json()['case_id']}").status_code == 200
        bad = nurse.post("/api/inbox", params={"name": "broken.pdf"}, content=b"not a pdf")
        assert bad.status_code == 422
        assert str(tmp_path) not in bad.json()["detail"]
        again = nurse.post("/api/inbox", params={"name": "after.pdf"}, content=pdf.read_bytes())
        assert again.status_code == 200
        # The reader is another process, at a lower priority than the server.
        reader = app.state.read_queue._executor().submit(os.getpid).result()
        assert reader != os.getpid()
        assert app.state.read_queue._executor().submit(os.nice, 0).result() == 10
    finally:
        app.state.read_queue.close()


def test_the_reader_saves_the_list_line_so_the_server_runs_no_rules_for_it(
    tmp_path, data_key, monkeypatch
):
    from medextract import api

    pdf = tmp_path / "source.pdf"
    write_mini_pdf(pdf)
    app = _app(tmp_path)
    nurse = sign_in(TestClient(app), "nurse")

    def refuse(*args, **kwargs):
        raise AssertionError("the server worked the list line out itself")

    monkeypatch.setattr(api, "evaluate_rules", refuse)
    sent = nurse.post("/api/inbox", params={"name": "lined.pdf"}, content=pdf.read_bytes())
    assert sent.status_code == 200
    case_id = sent.json()["case_id"]
    assert (tmp_path / "outputs" / case_id / "summary.json").is_file()
    listed = {case["case_id"]: case for case in nurse.get("/api/cases").json()["cases"]}
    assert listed[case_id]["medication_count"] == sent.json()["medication_count"]


def test_the_case_list_is_packed_for_a_browser_that_takes_it(tmp_path, data_key):
    import gzip

    pdf = tmp_path / "source.pdf"
    write_mini_pdf(pdf)
    nurse = sign_in(TestClient(_app(tmp_path)), "nurse")
    for number in range(12):
        sent = nurse.post(
            "/api/inbox", params={"name": f"packed-{number}.pdf"}, content=pdf.read_bytes()
        )
        assert sent.status_code == 200
    plain = nurse.get("/api/cases", headers={"Accept-Encoding": "identity"})
    assert "content-encoding" not in plain.headers
    with nurse.stream("GET", "/api/cases", headers={"Accept-Encoding": "gzip"}) as packed:
        assert packed.headers["content-encoding"] == "gzip"
        raw = b"".join(packed.iter_raw())
    assert json.loads(gzip.decompress(raw)) == plain.json()
    assert len(raw) < len(plain.content) / 3


def test_the_list_does_not_work_out_a_line_the_reader_is_still_working_out(
    tmp_path, data_key, monkeypatch
):
    from medextract import api, uploads

    pdf = tmp_path / "source.pdf"
    write_mini_pdf(pdf)
    app = _app(tmp_path)
    nurse = sign_in(TestClient(app), "nurse")
    sent = nurse.post("/api/inbox", params={"name": "midway.pdf"}, content=pdf.read_bytes())
    case_id = sent.json()["case_id"]
    # The moment between the reader writing the reading and saving the line.
    (tmp_path / "outputs" / case_id / "summary.json").unlink()
    app.state.summaries.clear()
    note = uploads.note_path(app.state.inbox, case_id)
    uploads.write_text_atomic(note, json.dumps({"case_id": case_id, "status": "reading"}))
    real = api.evaluate_rules

    def refuse(*args, **kwargs):
        raise AssertionError("the list ran the rules while the reader was at it")

    monkeypatch.setattr(api, "evaluate_rules", refuse)
    listed = {case["case_id"]: case for case in nurse.get("/api/cases").json()["cases"]}
    assert listed[case_id]["extracted"] is False
    monkeypatch.setattr(api, "evaluate_rules", real)
    note.unlink()
    listed = {case["case_id"]: case for case in nurse.get("/api/cases").json()["cases"]}
    assert listed[case_id]["extracted"] is True
    assert listed[case_id]["medication_count"] == sent.json()["medication_count"]
