"""Sign-in, roles, and the access log for the review API.

This is the demo's access control, and it is deliberately small:

- Accounts live in ``config/users.yaml`` (or the file named by
  ``MEDEXTRACT_USERS``) with a scrypt password hash and one role each.
- A sign-in sets an HttpOnly, SameSite=Strict cookie holding a signed,
  expiring session. Nothing is stored server-side.
- Every sign-in, refusal, case view, and page view is appended to
  ``access.jsonl`` beside the audit log.

It is not a HIPAA control set. There is no MFA, no password rotation, no
encryption at rest, and the committed accounts use published demo passwords.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from medextract.paths import config_dir, lines_from_end, review_dir

COOKIE = "medextract_session"
SESSION_SECONDS = 8 * 60 * 60
USERS_ENV = "MEDEXTRACT_USERS"
SECRET_ENV = "MEDEXTRACT_SECRET"

# What each role may do. "view" covers cases, pages, and rule findings.
PERMISSIONS: dict[str, frozenset[str]] = {
    "adjuster": frozenset({"view", "route"}),
    "clinician": frozenset({"view", "review"}),
    "admin": frozenset({"view", "access_log"}),
}

_MAX_FAILURES = 5
_FAILURE_WINDOW = 5 * 60
_SCRYPT = {"n": 2**14, "r": 8, "p": 1, "dklen": 32}
_LOG_LOCK = threading.Lock()


@dataclass(frozen=True)
class User:
    username: str
    name: str
    role: str

    def can(self, permission: str) -> bool:
        return permission in PERMISSIONS.get(self.role, frozenset())

    def public(self) -> dict[str, Any]:
        return {
            "username": self.username,
            "name": self.name,
            "role": self.role,
            "permissions": sorted(PERMISSIONS.get(self.role, frozenset())),
        }


def hash_password(password: str, *, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, **_SCRYPT)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, salt_hex, digest_hex = stored.split("$")
        if scheme != "scrypt":
            return False
        expected = bytes.fromhex(digest_hex)
        actual = hashlib.scrypt(
            password.encode("utf-8"), salt=bytes.fromhex(salt_hex), **_SCRYPT
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


def users_path() -> Path:
    override = os.environ.get(USERS_ENV)
    if override:
        return Path(override).resolve()
    return config_dir() / "users.yaml"


class UserStore:
    """Accounts from a YAML file, plus a per-username limit on failed sign-ins."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path or users_path()
        self._failures: dict[str, list[float]] = {}
        self._cache: tuple[float, dict[str, dict[str, Any]]] | None = None
        self._lock = threading.Lock()
        # A wrong username still costs one hash, so timing does not reveal
        # which usernames exist.
        self._decoy = hash_password(secrets.token_hex(8))

    def _records(self) -> dict[str, dict[str, Any]]:
        if not self._path.is_file():
            return {}
        mtime = self._path.stat().st_mtime
        if self._cache is not None and self._cache[0] == mtime:
            return self._cache[1]
        data = yaml.safe_load(self._path.read_text(encoding="utf-8")) or {}
        records: dict[str, dict[str, Any]] = {}
        for row in data.get("users") or []:
            if row.get("role") not in PERMISSIONS:
                raise ValueError(f"User {row.get('username')!r} has an unknown role")
            records[str(row["username"]).lower()] = row
        self._cache = (mtime, records)
        return records

    def locked(self, username: str) -> bool:
        cutoff = time.monotonic() - _FAILURE_WINDOW
        with self._lock:
            recent = [at for at in self._failures.get(username.lower(), []) if at > cutoff]
            self._failures[username.lower()] = recent
            return len(recent) >= _MAX_FAILURES

    def authenticate(self, username: str, password: str) -> User | None:
        key = username.strip().lower()
        record = self._records().get(key)
        stored = str(record["password_hash"]) if record else self._decoy
        ok = verify_password(password, stored) and record is not None
        with self._lock:
            if ok:
                self._failures.pop(key, None)
            else:
                self._failures.setdefault(key, []).append(time.monotonic())
                # Usernames are attacker-chosen. Keep the table bounded.
                if len(self._failures) > 10_000:
                    self._failures.clear()
        if not ok or record is None:
            return None
        return User(username=key, name=str(record.get("name") or key), role=record["role"])

    def get(self, username: str) -> User | None:
        record = self._records().get(username.lower())
        if record is None:
            return None
        return User(
            username=username.lower(),
            name=str(record.get("name") or username),
            role=record["role"],
        )


def session_secret() -> bytes:
    """The signing key. Without ``MEDEXTRACT_SECRET`` it is random per process,
    so a restart signs everyone out."""

    configured = os.environ.get(SECRET_ENV)
    if configured:
        return configured.encode("utf-8")
    return secrets.token_bytes(32)


def issue_session(user: User, secret: bytes, *, now: float | None = None) -> str:
    payload = {"u": user.username, "exp": int((now or time.time()) + SESSION_SECONDS)}
    body = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode()
    return f"{body}.{_sign(body, secret)}"


def read_session(token: str | None, secret: bytes, *, now: float | None = None) -> str | None:
    """Return the username in a valid, unexpired session token."""

    if not token or token.count(".") != 1:
        return None
    body, signature = token.split(".")
    if not hmac.compare_digest(signature, _sign(body, secret)):
        return None
    try:
        payload = json.loads(base64.urlsafe_b64decode(body.encode()))
        username, expires = str(payload["u"]), int(payload["exp"])
    except (ValueError, KeyError, TypeError):
        return None
    if expires < (now or time.time()):
        return None
    return username


def _sign(body: str, secret: bytes) -> str:
    return hmac.new(secret, body.encode("utf-8"), hashlib.sha256).hexdigest()


def access_log_path(root: Path | None = None) -> Path:
    return (root or review_dir()) / "access.jsonl"


def log_access(
    root: Path | None,
    *,
    action: str,
    username: str | None,
    role: str | None = None,
    case_id: str | None = None,
    page: int | None = None,
    detail: str | None = None,
) -> None:
    folder = root or review_dir()
    entry = {
        "ts": datetime.now(UTC).replace(microsecond=0).isoformat(),
        "user": (username or "")[:80] or None,
        "role": role,
        "action": action,
        "case_id": case_id,
        "page": page,
        "detail": detail,
    }
    line = json.dumps(entry) + "\n"
    with _LOG_LOCK:
        folder.mkdir(parents=True, exist_ok=True)
        with access_log_path(folder).open("a", encoding="utf-8") as handle:
            handle.write(line)


def read_access_log(root: Path | None = None, *, limit: int = 200) -> list[dict[str, Any]]:
    path = access_log_path(root)
    if not path.is_file():
        return []
    entries: list[dict[str, Any]] = []
    for line in lines_from_end(path):
        if len(entries) >= limit:
            break
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict):
            entries.append(entry)
    entries.reverse()
    return entries
