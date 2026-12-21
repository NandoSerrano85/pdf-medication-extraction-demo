"""Lock a backup so that only the holder of one private key can open it.

The machine that makes backups holds only the public half, which can lock
and cannot unlock. The private half is kept somewhere else (a safe, a key
service, another site), so neither the backup storage nor a break-in on the
server yields readable backups.

A backup is a stream: an X25519 key agreement gives a one-time AES-256-GCM
key, and the data follows in chunks. Each chunk is authenticated with its
position, and the last one is marked, so a backup that was cut short,
reordered or altered does not open.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import struct
from pathlib import Path
from typing import BinaryIO

MAGIC = b"MXB1"
CHUNK = 1024 * 1024


class BackupError(Exception):
    """The backup could not be opened: wrong key, cut short, or altered."""


def _x25519():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey

    return X25519PrivateKey, X25519PublicKey, serialization


def new_key_pair() -> tuple[str, str]:
    """A new (private, public) pair, each as one base64 line."""

    X25519PrivateKey, _, serialization = _x25519()
    private = X25519PrivateKey.generate()
    raw = serialization.Encoding.Raw
    private_bytes = private.private_bytes(
        raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
    )
    public_bytes = private.public_key().public_bytes(raw, serialization.PublicFormat.Raw)
    return (
        base64.b64encode(private_bytes).decode() + "\n",
        base64.b64encode(public_bytes).decode() + "\n",
    )


def _read_key(path: Path) -> bytes:
    key = base64.b64decode(path.read_text(encoding="utf-8").strip(), validate=True)
    if len(key) != 32:
        raise BackupError(f"{path.name} is not a backup key.")
    return key


def _stream_key(shared: bytes, ephemeral: bytes, recipient: bytes) -> bytes:
    prk = hmac.new(ephemeral + recipient, shared, hashlib.sha256).digest()
    return hmac.new(prk, b"medextract/backup/v1\x01", hashlib.sha256).digest()


def _nonce(counter: int, last: bool) -> bytes:
    return counter.to_bytes(11, "big") + (b"\x01" if last else b"\x00")


def seal_stream(source: BinaryIO, sink: BinaryIO, public_key_file: Path) -> int:
    """Lock everything from ``source`` into ``sink``. Returns the bytes read."""

    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    X25519PrivateKey, X25519PublicKey, serialization = _x25519()
    recipient = _read_key(public_key_file)
    ephemeral = X25519PrivateKey.generate()
    ephemeral_public = ephemeral.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    )
    shared = ephemeral.exchange(X25519PublicKey.from_public_bytes(recipient))
    cipher = AESGCM(_stream_key(shared, ephemeral_public, recipient))
    sink.write(MAGIC + ephemeral_public)
    total, counter = 0, 0
    chunk = source.read(CHUNK)
    while True:
        following = source.read(CHUNK)
        last = not following
        sealed = cipher.encrypt(_nonce(counter, last), chunk, MAGIC)
        sink.write(struct.pack(">I", len(sealed)) + sealed)
        total, counter = total + len(chunk), counter + 1
        if last:
            break
        chunk = following
    sink.flush()
    return total


def _read_exact(source: BinaryIO, size: int) -> bytes:
    data = b""
    while len(data) < size:
        piece = source.read(size - len(data))
        if not piece:
            break
        data += piece
    return data


def open_stream(source: BinaryIO, sink: BinaryIO, private_key_file: Path) -> int:
    """Unlock a backup into ``sink``. Raises BackupError and writes nothing
    further the moment anything does not check out."""

    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    X25519PrivateKey, X25519PublicKey, serialization = _x25519()
    header = _read_exact(source, len(MAGIC) + 32)
    if len(header) != len(MAGIC) + 32 or not header.startswith(MAGIC):
        raise BackupError("This is not a medextract backup.")
    private = X25519PrivateKey.from_private_bytes(_read_key(private_key_file))
    recipient = private.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    )
    ephemeral_public = header[len(MAGIC) :]
    shared = private.exchange(X25519PublicKey.from_public_bytes(ephemeral_public))
    cipher = AESGCM(_stream_key(shared, ephemeral_public, recipient))
    total, counter = 0, 0
    size_bytes = _read_exact(source, 4)
    while True:
        if len(size_bytes) != 4:
            raise BackupError("The backup is cut short.")
        (size,) = struct.unpack(">I", size_bytes)
        if size > CHUNK + 16:
            raise BackupError("The backup is damaged.")
        sealed = _read_exact(source, size)
        size_bytes = _read_exact(source, 4)
        last = not size_bytes
        try:
            chunk = cipher.decrypt(_nonce(counter, last), sealed, MAGIC)
        except InvalidTag as exc:
            raise BackupError(
                "The backup does not open: wrong key, or it was cut short or altered."
            ) from exc
        sink.write(chunk)
        total, counter = total + len(chunk), counter + 1
        if last:
            sink.flush()
            return total
