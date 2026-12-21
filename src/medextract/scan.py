"""Scan a file for malware before it is stored.

The scanner is ClamAV's ``clamd``, reached over a local socket that only the
app and the scanner share. The bytes are streamed to it from memory, so a
file is scanned before anything of it is written to disk, and the scanner
needs no access to the stored files. In the Docker stack the scanner has no
network at all. Its signatures are fetched by a second container that never
sees a file.

Scanning is on when ``MEDEXTRACT_SCAN_SOCKET`` names the socket. When it is
on and the scanner does not answer, files are refused: an unscanned file is
never let through. When it is not set, nothing is scanned and ``status``
says so.

A scan answers one question: does this file match a known signature. A clean
answer is not proof that a file is harmless.
"""

from __future__ import annotations

import os
import socket
import struct

SOCKET_ENV = "MEDEXTRACT_SCAN_SOCKET"
TIMEOUT_ENV = "MEDEXTRACT_SCAN_SECONDS"
_CHUNK = 64 * 1024


class ScanError(Exception):
    """The file was not scanned. It must not be stored."""


class Infected(ScanError):
    """The scanner matched the file against a signature."""

    def __init__(self, signature: str) -> None:
        super().__init__(f"The virus scanner stopped this file ({signature}).")
        self.signature = signature


class ScannerDown(ScanError):
    """The scanner is switched on and did not give an answer."""

    def __init__(self, why: str) -> None:
        super().__init__("The virus scanner is not answering. Try again in a minute.")
        self.why = why


def socket_path() -> str | None:
    value = os.environ.get(SOCKET_ENV, "").strip()
    return None if value.lower() in ("", "off", "0", "no", "false") else value


def enabled() -> bool:
    return socket_path() is not None


def _timeout() -> float:
    try:
        return max(1.0, float(os.environ.get(TIMEOUT_ENV, "") or 120))
    except ValueError:
        return 120.0


def _ask(command: bytes, body: bytes | None = None) -> str:
    path = socket_path()
    if path is None:
        raise ScannerDown("no socket is configured")
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(_timeout())
            conn.connect(path)
            conn.sendall(command)
            if body is not None:
                for start in range(0, len(body), _CHUNK):
                    piece = body[start : start + _CHUNK]
                    conn.sendall(struct.pack("!L", len(piece)) + piece)
                conn.sendall(struct.pack("!L", 0))
            answer = b""
            while not answer.endswith(b"\0") and len(answer) < 4096:
                got = conn.recv(4096)
                if not got:
                    break
                answer += got
    except OSError as exc:
        raise ScannerDown(str(exc) or exc.__class__.__name__) from exc
    return answer.rstrip(b"\0").decode("utf-8", "replace").strip()


def check(data: bytes) -> bool:
    """Scan ``data``. True when it was scanned and is clean, False when scanning is off.

    Raises ``Infected`` on a match and ``ScannerDown`` when the scanner is on
    and gave no usable answer, which includes a file larger than it accepts.
    """

    if not enabled():
        return False
    answer = _ask(b"zINSTREAM\0", data)
    if answer.endswith("FOUND"):
        signature = answer.removeprefix("stream:").removesuffix("FOUND").strip()
        raise Infected(signature[:120] or "unnamed signature")
    if answer.endswith("OK"):
        return True
    raise ScannerDown(answer[:200] or "no answer")


def status() -> dict[str, str | bool | None]:
    """Whether scanning is on, whether the scanner answers, and its signature version."""

    if not enabled():
        return {"on": False, "answering": False, "version": None}
    try:
        version = _ask(b"zVERSION\0")
    except ScannerDown:
        return {"on": True, "answering": False, "version": None}
    return {"on": True, "answering": bool(version), "version": version or None}
