"""Encrypt what the app stores, before it leaves the process.

Everything sealed here uses AES-256-GCM. Each sealed value carries the id of
the key that made it, so keys can be changed without rewriting old data: the
key file lists one key per line as ``id:base64``, the first line seals new
values, and every line can open old ones.

The key comes from the file named by ``MEDEXTRACT_DATA_KEY_FILE``. Without
that variable nothing is encrypted and the app behaves as the local demo
always has.

Three separate keys are derived from each line, so no key does two jobs:
one seals values, one makes look-up hashes of case ids, and one links log
entries into a chain.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import threading
from dataclasses import dataclass
from pathlib import Path

KEY_FILE_ENV = "MEDEXTRACT_DATA_KEY_FILE"
MAGIC = b"MXE1"
_NONCE = 12


class SealError(Exception):
    """A sealed value could not be opened: wrong key, or it was altered."""


def _derive(master: bytes, purpose: str) -> bytes:
    # HKDF-SHA256 (RFC 5869) with one output block, which is all 32 bytes need.
    prk = hmac.new(b"medextract/v1", master, hashlib.sha256).digest()
    return hmac.new(prk, purpose.encode() + b"\x01", hashlib.sha256).digest()


@dataclass(frozen=True)
class _Key:
    key_id: str
    seal: bytes
    index: bytes
    chain: bytes
    sign: bytes


class KeyRing:
    """The keys from one key file. The first is used for everything new."""

    def __init__(self, lines: list[tuple[str, bytes]]) -> None:
        if not lines:
            raise ValueError("The key file holds no key.")
        self._keys: dict[str, _Key] = {}
        for key_id, master in lines:
            if len(master) != 32:
                raise ValueError(f"Key {key_id!r} must be 32 bytes.")
            if not key_id or ":" in key_id or len(key_id.encode()) > 255:
                raise ValueError("A key id must be 1 to 255 bytes with no colon.")
            if key_id in self._keys:
                raise ValueError(f"Key id {key_id!r} appears twice.")
            self._keys[key_id] = _Key(
                key_id,
                seal=_derive(master, "seal"),
                index=_derive(master, "index"),
                chain=_derive(master, "chain"),
                sign=_derive(master, "change-signature"),
            )
        self._active = self._keys[lines[0][0]]
        # Look-up hashes must not change when a new key is added, or old rows
        # would stop being found. They always use the oldest key in the file.
        self._index_key = self._keys[lines[-1][0]].index
        # The same holds for change signatures: old ones must stay checkable.
        self._sign_key = self._keys[lines[-1][0]].sign

    @classmethod
    def from_file(cls, path: Path) -> KeyRing:
        lines = []
        for key_id, locked, material in read_key_file(path):
            lines.append((key_id, unlock_key(material) if locked else material))
        return cls(lines)

    @classmethod
    def generate(cls, key_id: str = "test") -> KeyRing:
        return cls([(key_id, secrets.token_bytes(32))])

    @property
    def active_id(self) -> str:
        return self._active.key_id

    def seal(self, plaintext: bytes, *, context: str) -> bytes:
        """Encrypt. ``context`` says where the value belongs (which table,
        which case), and a value moved anywhere else will not open."""

        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        key = self._active
        key_id = key.key_id.encode()
        nonce = secrets.token_bytes(_NONCE)
        header = MAGIC + bytes([len(key_id)]) + key_id
        sealed = AESGCM(key.seal).encrypt(nonce, plaintext, header + context.encode())
        return header + nonce + sealed

    def open(self, sealed: bytes, *, context: str) -> bytes:
        from cryptography.exceptions import InvalidTag
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        sealed = bytes(sealed)
        if not sealed.startswith(MAGIC) or len(sealed) < len(MAGIC) + 1:
            raise SealError("This value is not sealed.")
        id_end = len(MAGIC) + 1 + sealed[len(MAGIC)]
        key = self._keys.get(sealed[len(MAGIC) + 1 : id_end].decode("utf-8", "replace"))
        if key is None:
            raise SealError("This value was sealed with a key that is not in the key file.")
        header = sealed[:id_end]
        nonce, body = sealed[id_end : id_end + _NONCE], sealed[id_end + _NONCE :]
        try:
            return AESGCM(key.seal).decrypt(nonce, body, header + context.encode())
        except InvalidTag as exc:
            raise SealError("This value was altered, or belongs somewhere else.") from exc

    def lookup(self, value: str) -> bytes:
        """A keyed hash to find rows by, so the database never holds the value."""

        return hmac.new(self._index_key, value.encode("utf-8"), hashlib.sha256).digest()

    def signing_key(self) -> bytes:
        """The key change log entries are signed with. See ``medextract.signing``."""

        return self._sign_key

    def link(self, sealed: bytes, previous: bytes, *, stream: str) -> bytes:
        """The chain value for a log entry: a keyed hash over it and the one before."""

        key = self._key_of(sealed)
        message = stream.encode() + b"\x00" + previous + sealed
        return hmac.new(key.chain, message, hashlib.sha256).digest()

    def _key_of(self, sealed: bytes) -> _Key:
        sealed = bytes(sealed)
        id_end = len(MAGIC) + 1 + sealed[len(MAGIC)]
        key = self._keys.get(sealed[len(MAGIC) + 1 : id_end].decode("utf-8", "replace"))
        if key is None:
            raise SealError("This entry was sealed with a key that is not in the key file.")
        return key


# -- Where the key comes from ------------------------------------------------
#
# A key file line is ``id:base64`` (the key itself) or ``id:locked:base64``
# (the key locked by a key service). Locked keys are useless to anyone who
# copies the file: they are unlocked once at start, in memory, by whatever
# ``MEDEXTRACT_KEY_UNLOCK`` names. No host is built in:
#
#   command      run ``MEDEXTRACT_KEY_UNLOCK_COMMAND``. The locked bytes go to
#                its input and the key comes back on its output, raw or in
#                base64. Any host's own tool fits: AWS KMS, Google Cloud KMS,
#                Azure Key Vault, HashiCorp Vault, a hardware module.
#   master-file  unlock with a master key in ``MEDEXTRACT_MASTER_KEY_FILE``,
#                kept somewhere the data is not (another disk, a mounted
#                secret). The reference provider, and the one the tests use.

UNLOCK_ENV = "MEDEXTRACT_KEY_UNLOCK"
UNLOCK_COMMAND_ENV = "MEDEXTRACT_KEY_UNLOCK_COMMAND"
LOCK_COMMAND_ENV = "MEDEXTRACT_KEY_LOCK_COMMAND"
MASTER_FILE_ENV = "MEDEXTRACT_MASTER_KEY_FILE"
_COMMAND_SECONDS = 30
_WRAP_CONTEXT = b"medextract/key-wrap/v1"


def read_key_file(path: Path) -> list[tuple[str, bool, bytes]]:
    """Each line as (key id, whether it is locked, the key or its locked form)."""

    entries = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        raw = raw.strip()
        if not raw or raw.startswith("#"):
            continue
        key_id, _, rest = raw.partition(":")
        locked = rest.startswith("locked:")
        encoded = rest[len("locked:") :] if locked else rest
        entries.append((key_id, locked, base64.b64decode(encoded, validate=True)))
    return entries


def format_key_line(key_id: str, material: bytes, *, locked: bool) -> str:
    marker = "locked:" if locked else ""
    return f"{key_id}:{marker}{base64.b64encode(material).decode()}\n"


def _provider() -> str:
    name = os.environ.get(UNLOCK_ENV, "").strip().lower()
    if name not in {"command", "master-file"}:
        raise RuntimeError(
            f"The key file holds a locked key. Set {UNLOCK_ENV} to command or "
            "master-file to say what unlocks it."
        )
    return name


def _master_key() -> bytes:
    configured = os.environ.get(MASTER_FILE_ENV)
    if not configured:
        raise RuntimeError(f"Set {MASTER_FILE_ENV} to the file holding the master key.")
    key = base64.b64decode(Path(configured).read_text(encoding="utf-8").strip(), validate=True)
    if len(key) != 32:
        raise RuntimeError("The master key must be 32 bytes in base64.")
    return key


def _run_key_command(variable: str, data: bytes) -> bytes:
    import shlex
    import subprocess

    command = os.environ.get(variable, "").strip()
    if not command:
        raise RuntimeError(f"Set {variable} to the command that talks to the key service.")
    try:
        # No shell, and the key material travels on a pipe, never as an argument.
        done = subprocess.run(
            shlex.split(command), input=data, capture_output=True,
            timeout=_COMMAND_SECONDS, check=False,
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"The key service command could not run: {exc}") from exc
    if done.returncode != 0:
        # Its error text is not repeated: it could contain key material.
        raise RuntimeError(f"The key service command failed with status {done.returncode}.")
    return done.stdout


def _raw_or_base64(output: bytes, *, exact: int | None = None) -> bytes:
    if exact is not None and len(output) == exact:
        return output
    try:
        return base64.b64decode(output.strip(), validate=True)
    except ValueError:
        return output


def unlock_key(locked: bytes) -> bytes:
    """Turn a locked key from the key file into the 32-byte key, in memory."""

    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    if _provider() == "master-file":
        try:
            key = AESGCM(_master_key()).decrypt(locked[:_NONCE], locked[_NONCE:], _WRAP_CONTEXT)
        except InvalidTag as exc:
            raise RuntimeError("The master key does not unlock this data key.") from exc
    else:
        key = _raw_or_base64(_run_key_command(UNLOCK_COMMAND_ENV, locked), exact=32)
    if len(key) != 32:
        raise RuntimeError("The key service did not return a 32-byte key.")
    return key


def lock_key(key: bytes) -> bytes:
    """Lock a 32-byte key with the configured key service, for the key file."""

    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    if len(key) != 32:
        raise ValueError("A data key must be 32 bytes.")
    if _provider() == "master-file":
        nonce = secrets.token_bytes(_NONCE)
        return nonce + AESGCM(_master_key()).encrypt(nonce, key, _WRAP_CONTEXT)
    locked = _raw_or_base64(_run_key_command(LOCK_COMMAND_ENV, key))
    if not locked or locked == key:
        raise RuntimeError("The key service command returned nothing usable.")
    return locked


def is_sealed(data: bytes) -> bool:
    return data.startswith(MAGIC)


_RING_LOCK = threading.Lock()
_RING: tuple[str, float, KeyRing] | None = None


def keyring() -> KeyRing | None:
    """The configured key ring, or None when encryption is not set up."""

    global _RING
    configured = os.environ.get(KEY_FILE_ENV)
    if not configured:
        return None
    path = Path(configured)
    mtime = path.stat().st_mtime
    with _RING_LOCK:
        if _RING is None or _RING[0] != configured or _RING[1] != mtime:
            _RING = (configured, mtime, KeyRing.from_file(path))
        return _RING[2]
