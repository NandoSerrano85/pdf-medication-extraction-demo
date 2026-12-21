"""Virus scanning of files before they are stored.

A small stand-in for the scanner speaks clamd's stream protocol on a local
socket, so these tests run without ClamAV. scripts/stack_smoke.sh checks the
real scanner in the built stack.
"""

import io
import json
import shutil
import socket
import struct
import tempfile
import threading
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from medextract import scan
from medextract.api import create_app
from medextract.backup import new_key_pair, seal_stream
from medextract.bootstrap import new_key_line
from medextract.cli import main
from medextract.paths import repo_root
from medextract.pipeline import extract_folder
from test_api_and_llm import sign_in, write_mini_pdf

# The harmless string every scanner reports as a test virus. Kept in two
# halves so no scanner on a developer's machine takes this file for one.
TEST_VIRUS = (
    rb"X5O!P%@AP[4\PZX54(P^)7CC)7}$EICAR-STANDARD-ANT" + rb"IVIRUS-TEST-FILE!$H+H*"
)


class FakeScanner:
    """Answers INSTREAM and VERSION the way clamd does."""

    def __init__(self, folder: Path) -> None:
        self.path = str(folder / "clamd.sock")
        self.seen: list[bytes] = []
        self.answer_with: bytes | None = None
        self._server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._server.bind(self.path)
        self._server.listen(8)
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while True:
            try:
                conn, _ = self._server.accept()
            except OSError:
                return
            with conn:
                command = b""
                while not command.endswith(b"\0"):
                    command += conn.recv(1)
                if command == b"zVERSION\0":
                    conn.sendall(b"ClamAV 1.5.5/28210/Sun Dec 13 06:26:32 2026\0")
                    continue
                body = b""
                while True:
                    (size,) = struct.unpack("!L", self._exactly(conn, 4))
                    if size == 0:
                        break
                    body += self._exactly(conn, size)
                self.seen.append(body)
                if self.answer_with is not None:
                    conn.sendall(self.answer_with)
                elif TEST_VIRUS in body:
                    conn.sendall(b"stream: Eicar-Test-Signature FOUND\0")
                else:
                    conn.sendall(b"stream: OK\0")

    @staticmethod
    def _exactly(conn: socket.socket, count: int) -> bytes:
        got = b""
        while len(got) < count:
            got += conn.recv(count - len(got))
        return got

    def close(self) -> None:
        self._server.close()


@pytest.fixture
def scanner(monkeypatch):
    # A short folder name: a socket path has a small length limit.
    folder = Path(tempfile.mkdtemp(prefix="mx"))
    fake = FakeScanner(folder)
    monkeypatch.setenv(scan.SOCKET_ENV, fake.path)
    yield fake
    fake.close()
    shutil.rmtree(folder, ignore_errors=True)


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
    (samples / "manifest.json").write_text(json.dumps({"cases": []}), encoding="utf-8")
    return create_app(
        root=tmp_path, outputs=tmp_path / "outputs", reviews=tmp_path / "review",
        samples=samples, inbox=tmp_path / "inbox",
    )  # fmt: skip


def _pdf_bytes(tmp_path) -> bytes:
    write_mini_pdf(tmp_path / "source" / "note.pdf")
    return (tmp_path / "source" / "note.pdf").read_bytes()


def _log(app, tmp_path):
    admin = sign_in(TestClient(app), "admin")
    return admin.get("/api/access-log").json()["entries"]


def test_scanning_is_off_until_a_socket_is_named(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv(scan.SOCKET_ENV, raising=False)
    assert scan.enabled() is False and scan.check(TEST_VIRUS) is False
    for value in ("off", "OFF", "0", " "):
        monkeypatch.setenv(scan.SOCKET_ENV, value)
        assert scan.enabled() is False
    app = _app(tmp_path)
    assert TestClient(app).get("/api/health").json()["virus_scan"] is False
    assert main(["scan-status"]) == 0
    assert "off" in capsys.readouterr().out


def test_a_clean_file_is_scanned_whole_and_then_stored(tmp_path, data_key, scanner):
    app, body = _app(tmp_path), _pdf_bytes(tmp_path)
    assert TestClient(app).get("/api/health").json()["virus_scan"] is True
    nurse = sign_in(TestClient(app), "nurse")
    sent = nurse.post("/api/inbox", params={"name": "Clinic Note.pdf"}, content=body)
    assert sent.status_code == 200, sent.text
    # The scanner was given exactly the bytes that were sent.
    assert scanner.seen == [body]
    assert (tmp_path / "inbox" / f"{sent.json()['case_id']}.pdf").is_file()


def test_a_file_the_scanner_stops_is_refused_never_stored_and_logged(
    tmp_path, data_key, scanner
):
    app = _app(tmp_path)
    nurse = sign_in(TestClient(app), "nurse")
    bad = _pdf_bytes(tmp_path) + TEST_VIRUS
    for params in ({"name": "Referral.pdf"}, {"name": "Referral.pdf", "background": 1}):
        sent = nurse.post("/api/inbox", params=params, content=bad)
        assert sent.status_code == 422
        assert "virus scanner stopped this file" in sent.json()["detail"]
    # Nothing of it is on disk, readable or encrypted, and it is not a case.
    assert not [p for p in (tmp_path / "inbox").rglob("*") if p.is_file()]
    assert not (tmp_path / "outputs").exists() or not list((tmp_path / "outputs").iterdir())
    assert nurse.get("/api/cases").json()["cases"] == []
    stopped = [e for e in _log(app, tmp_path) if e["action"] == "upload_stopped_by_scan"]
    assert stopped and stopped[0]["case_id"].startswith("packet-")
    assert stopped[0]["detail"] == "Eicar-Test-Signature" and stopped[0]["user"] == "nurse"


def test_when_the_scanner_does_not_answer_nothing_gets_through(tmp_path, data_key, monkeypatch):
    monkeypatch.setenv(scan.SOCKET_ENV, str(tmp_path / "nobody-listens.sock"))
    app, body = _app(tmp_path), _pdf_bytes(tmp_path)
    nurse = sign_in(TestClient(app), "nurse")
    sent = nurse.post("/api/inbox", params={"name": "Clinic Note.pdf"}, content=body)
    assert sent.status_code == 503
    assert sent.json()["detail"] == "The virus scanner is not answering. Try again in a minute."
    assert not [p for p in (tmp_path / "inbox").rglob("*") if p.is_file()]
    assert any(e["action"] == "upload_not_scanned" for e in _log(app, tmp_path))
    assert main(["scan-status"]) == 1


def test_an_answer_that_is_not_a_clear_ok_counts_as_not_scanned(scanner):
    scanner.answer_with = b"INSTREAM size limit exceeded. ERROR\0"
    with pytest.raises(scan.ScannerDown) as caught:
        scan.check(b"anything")
    assert "size limit" in caught.value.why
    scanner.answer_with = b""
    with pytest.raises(scan.ScannerDown):
        scan.check(b"anything")


def test_a_large_file_reaches_the_scanner_in_one_piece(scanner):
    body = bytes(range(256)) * 1024 * 3  # 768 KB, many chunks
    assert scan.check(body) is True
    assert scanner.seen == [body]


def test_status_gives_the_signature_version(scanner, capsys):
    state = scan.status()
    assert state["on"] and state["answering"] and state["version"].startswith("ClamAV 1.5.5/")
    assert main(["scan-status"]) == 0
    assert "ClamAV 1.5.5/28210" in capsys.readouterr().out


def test_a_locked_drop_the_scanner_stops_stays_locked(tmp_path, data_key, scanner, monkeypatch):
    private, public = new_key_pair()
    (tmp_path / "drop.key").write_text(private, encoding="utf-8")
    (tmp_path / "drop.pub").write_text(public, encoding="utf-8")
    monkeypatch.setenv("MEDEXTRACT_DROP_KEY_FILE", str(tmp_path / "drop.key"))
    inbox, outputs = tmp_path / "inbox", tmp_path / "outputs"
    inbox.mkdir()
    good = _pdf_bytes(tmp_path)
    for name, content in (("Good.pdf", good), ("Bad.pdf", good + TEST_VIRUS)):
        sink = io.BytesIO()
        seal_stream(io.BytesIO(content), sink, tmp_path / "drop.pub")
        (inbox / f"{name}.locked").write_bytes(sink.getvalue())

    done, failed = extract_folder(inbox, provider="offline", destination=outputs, inbox=inbox)
    assert [extraction.case_id for extraction in done] == ["good"]
    assert [name for name, _ in failed] == ["Bad.pdf.locked"]
    assert "virus scanner stopped this file" in failed[0][1]
    assert (inbox / "Bad.pdf.locked").is_file() and not (inbox / "Bad.pdf").exists()
    assert not (inbox / "Good.pdf.locked").exists()


def test_the_scanner_has_no_network_and_the_updater_never_sees_a_file():
    root = repo_root()
    compose = yaml.safe_load((root / "docker-compose.yml").read_text(encoding="utf-8"))
    services = compose["services"]
    scanner_service, updater = services["scanner"], services["scanner-updates"]
    assert scanner_service["network_mode"] == "none" and "networks" not in scanner_service
    assert "/var/lib/clamav:ro" in " ".join(scanner_service["volumes"])
    # The updater mounts the signatures and nothing else: no socket, no data.
    assert updater["volumes"] == ["scanner-signatures:/var/lib/clamav"]
    assert updater["networks"] == ["signatures"]
    assert "internal" not in (compose["networks"]["signatures"] or {})
    on_it = [name for name, svc in services.items() if "signatures" in (svc.get("networks") or [])]
    assert on_it == ["scanner-updates"]
    app = services["app"]
    assert "scanner-socket:/run/scanner:ro" in app["volumes"]
    assert app["depends_on"]["scanner"] == {"condition": "service_healthy"}
    assert app["environment"]["MEDEXTRACT_SCAN_SOCKET"].endswith("/run/scanner/clamd.sock}")
    # No listener on any network.
    conf = (root / "docker/scanner/clamd.conf").read_text(encoding="utf-8")
    assert "TCPSocket" not in conf and "TCPAddr" not in conf
