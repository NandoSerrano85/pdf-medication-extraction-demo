"""Sign-in, roles, and the access log for the review API.

This is the demo's access control, and it is deliberately small:

- Accounts live in ``config/users.yaml`` (or the file named by
  ``MEDEXTRACT_USERS``) with a scrypt password hash and one role each.
- A sign-in sets an HttpOnly, SameSite=Strict cookie holding a signed,
  expiring session. It ends after ``MEDEXTRACT_IDLE_MINUTES`` (15) without a
  request, and after eight hours whatever happens.
- Signing out, or ``python -m medextract sessions end``, ends a session on
  the server, so a copy of the cookie stops working too (``SessionEnds``).
- Every sign-in, refusal, case view, and page view is appended to the access
  log: ``access.jsonl`` beside the audit log, or the encrypted database when
  one is configured (see ``medextract.store``).

- An account with a ``totp_secret`` also needs the six-digit code from an
  authenticator app (RFC 6238). ``MEDEXTRACT_REQUIRE_TOTP=1`` refuses any
  account that has none. A code works once.

- A person with a sign-in code can make a set of recovery codes. Each one
  stands in for the authenticator code once, for the day the phone is lost.
- An admin adds accounts, changes a role, turns an account off or on and
  removes one from the Accounts screen. A removed account keeps its name and
  role on record, and its username is never given to anyone else, so every
  signed change in the change log still points at one person.

It is not a HIPAA control set. There is no password rotation, and the
committed accounts use published demo passwords.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from medextract.paths import config_dir, review_dir
from medextract.store import store_for

COOKIE = "medextract_session"
SESSION_SECONDS = 8 * 60 * 60
IDLE_ENV = "MEDEXTRACT_IDLE_MINUTES"
IDLE_MINUTES = 15
# A session is given a fresh "last seen" time at most this often.
REFRESH_SECONDS = 60
USERS_ENV = "MEDEXTRACT_USERS"
SECRET_ENV = "MEDEXTRACT_SECRET"
SECRET_FILE_ENV = "MEDEXTRACT_SECRET_FILE"
REQUIRE_TOTP_ENV = "MEDEXTRACT_REQUIRE_TOTP"
TOTP_STEP = 30
TOTP_DIGITS = 6
PASSWORD_MIN = 12
# How many recovery codes a set holds, and the letters and digits they use
# (none that are easy to mistake for one another: no 0, 1, i, l or o).
RECOVERY_CODES = 8
RECOVERY_LENGTH = 10
_RECOVERY_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"

# What each role may do. "view" covers cases, pages, and rule findings.
PERMISSIONS: dict[str, frozenset[str]] = {
    "adjuster": frozenset({"view", "route", "upload"}),
    # "prior_auth": prepare a prior authorization request to the insurer.
    # "link_patients": merge two patient records that are one person, or
    # move a packet out of a record it does not belong in.
    "clinician": frozenset({"view", "review", "upload", "prior_auth", "link_patients"}),
    # A physician reviews like a clinician and can also give the final
    # sign-off, clear a history or opioid warning, and answer for the
    # medications that list them as prescriber. Only a physician writes a
    # new medication order in the app ("write_order").
    "doctor": frozenset(
        {
            "view",
            "review",
            "upload",
            "prior_auth",
            "sign_off",
            "clear_warning",
            "own_prescriptions",
            "write_order",
            "link_patients",
        }
    ),
    # An admin sees every patient, to follow up on anyone's work, and says
    # who else sees which patient ("assign").
    "admin": frozenset({"view", "access_log", "accounts", "assign", "link_patients"}),
}
# Roles that see only the patients assigned to them (medextract.assignments).
ASSIGNED_ROLES = frozenset({"clinician", "doctor", "adjuster"})

_MAX_FAILURES = 5
_FAILURE_WINDOW = 5 * 60
_SCRYPT = {"n": 2**14, "r": 8, "p": 1, "dklen": 32}
_LOG_LOCK = threading.Lock()


@dataclass(frozen=True)
class User:
    username: str
    name: str
    role: str
    # For a doctor: the names this person is written as on a prescription.
    prescriber_names: tuple[str, ...] = ()
    # An admin marked this account as seeing every patient, assigned or not.
    all_patients: bool = False

    @property
    def sees_all(self) -> bool:
        """Every patient, not only the ones assigned to this person."""

        return self.role not in ASSIGNED_ROLES or self.all_patients

    def can(self, permission: str) -> bool:
        return permission in PERMISSIONS.get(self.role, frozenset())

    def public(self) -> dict[str, Any]:
        return {
            "username": self.username,
            "name": self.name,
            "role": self.role,
            "permissions": sorted(PERMISSIONS.get(self.role, frozenset())),
            "sees_all": self.sees_all,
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


def password_problem(password: str, username: str = "") -> str | None:
    """Why a new password is not acceptable, or None when it is.

    Long beats clever: twelve characters or more, not one character repeated,
    not the username, and not one of the passwords everyone tries first.
    """

    lowered = password.lower()
    if len(password) < PASSWORD_MIN:
        return f"use at least {PASSWORD_MIN} characters"
    if len(set(password)) < 5:
        return "use more than a few different characters"
    if username and username.lower() in lowered:
        return "do not put the username in the password"
    if any(word in lowered for word in _COMMON_PASSWORDS):
        return "this contains one of the most common passwords"
    return None


_COMMON_PASSWORDS = (
    "password", "123456", "qwerty", "letmein", "welcome", "admin123", "iloveyou",
    "abc123", "monkey", "dragon", "111111", "changeme", "-demo",
)  # fmt: skip


def new_totp_secret() -> str:
    """A fresh secret for an authenticator app: 160 random bits in base32."""

    return base64.b32encode(secrets.token_bytes(20)).decode("ascii")


def _totp_key(secret: str) -> bytes:
    cleaned = secret.replace(" ", "").replace("-", "").upper()
    return base64.b32decode(cleaned + "=" * (-len(cleaned) % 8))


def totp_code(secret: str, at: float | None = None, *, step: int | None = None) -> str:
    """The six-digit code for a moment in time (RFC 6238, SHA-1, 30 seconds)."""

    counter = step if step is not None else int((time.time() if at is None else at) // TOTP_STEP)
    digest = hmac.new(_totp_key(secret), counter.to_bytes(8, "big"), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    number = int.from_bytes(digest[offset : offset + 4], "big") & 0x7FFFFFFF
    return str(number % 10**TOTP_DIGITS).zfill(TOTP_DIGITS)


def totp_step(secret: str, code: str, at: float | None = None) -> int | None:
    """The time step a code belongs to, or None if it is wrong.

    The step before and the step after are accepted too, so a phone clock
    that is half a minute out still works.
    """

    typed = "".join(ch for ch in code if ch.isdigit())
    if len(typed) != TOTP_DIGITS:
        return None
    current = int((time.time() if at is None else at) // TOTP_STEP)
    found = None
    try:
        for step in (current - 1, current, current + 1):
            if hmac.compare_digest(totp_code(secret, step=step), typed):
                found = step
    except (ValueError, TypeError):
        return None
    return found


def totp_uri(secret: str, username: str, issuer: str = "MedExtract") -> str:
    """The address an authenticator app reads, typed in or as a QR code."""

    from urllib.parse import quote

    label = quote(f"{issuer}:{username}")
    return f"otpauth://totp/{label}?secret={secret}&issuer={quote(issuer)}&digits={TOTP_DIGITS}"


def totp_required() -> bool:
    return os.environ.get(REQUIRE_TOTP_ENV, "").strip().lower() in {"1", "true", "yes"}


def new_recovery_code() -> str:
    """One recovery code, written as two groups of five: ``k7mwp-3xq9d``."""

    raw = "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(RECOVERY_LENGTH))
    return f"{raw[:5]}-{raw[5:]}"


def recovery_shape(typed: str) -> str | None:
    """What was typed, as a recovery code without its dash, or None when it
    is not shaped like one (a six-digit authenticator code, for instance)."""

    cleaned = "".join(ch for ch in typed.lower() if ch.isalnum())
    return cleaned if len(cleaned) == RECOVERY_LENGTH else None


def _recovery_digest(cleaned: str, salt: bytes) -> str:
    # The same slow hash as a password, so a stolen copy of the store does
    # not give the codes away.
    return hashlib.scrypt(cleaned.encode("utf-8"), salt=salt, **_SCRYPT).hex()


def users_path() -> Path:
    override = os.environ.get(USERS_ENV)
    if override:
        return Path(override).resolve()
    return config_dir() / "users.yaml"


class AccountError(ValueError):
    """A change to an account that cannot be made, with the reason for the person."""


_USERNAME = re.compile(r"^[a-z0-9][a-z0-9._-]{2,31}$")


class UserStore:
    """Accounts from a YAML file, changes to them made from the screen, and a
    per-username limit on failed sign-ins."""

    # Not a valid case id, so it can never collide with a case.
    _KEY = ".accounts"
    _CACHE_SECONDS = 5.0

    def __init__(self, path: Path | None = None, root: Path | None = None) -> None:
        self._path = path or users_path()
        # Where accounts made or changed from the screen are kept: the same
        # store as review state (the encrypted database in the Docker stack).
        # None means the accounts file is all there is.
        self._root = root
        self._failures: dict[str, list[float]] = {}
        self._cache: tuple[float, dict[str, dict[str, Any]]] | None = None
        self._changes: tuple[float, dict[str, dict[str, Any]]] | None = None
        self._lock = threading.Lock()
        # A wrong username still costs one hash, so timing does not reveal
        # which usernames exist.
        self._decoy = hash_password(secrets.token_hex(8))

    def _file_records(self) -> dict[str, dict[str, Any]]:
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

    def _stored_changes(self, *, fresh: bool = False) -> dict[str, dict[str, Any]]:
        """Accounts made or changed from the screen, by username."""

        if self._root is None:
            return {}
        kept = self._changes
        if not fresh and kept and time.monotonic() - kept[0] < self._CACHE_SECONDS:
            return kept[1]
        found = store_for(self._root).read(self._KEY, "route")
        try:
            data = json.loads(found[0]) if found else {}
        except ValueError:
            data = {}
        changes = {
            str(name).lower(): dict(row)
            for name, row in data.items()
            if isinstance(row, dict) and row.get("role") in PERMISSIONS
        }
        self._changes = (time.monotonic(), changes)
        return changes

    def _all_records(self) -> dict[str, dict[str, Any]]:
        """Every account, disabled ones included. A change made from the
        screen wins over the accounts file."""

        merged = {name: {**row, "source": "file"} for name, row in self._file_records().items()}
        for name, row in self._stored_changes().items():
            # What is left of a removed account stands alone: the password
            # the accounts file still holds for it must not come back.
            base = {} if row.get("removed") else merged.get(name, {})
            merged[name] = {**base, **row, "username": name, "source": "screen"}
        return merged

    def _kept_records(self) -> dict[str, dict[str, Any]]:
        """Every account that has not been removed, turned-off ones included."""

        return {name: row for name, row in self._all_records().items() if not row.get("removed")}

    def _records(self) -> dict[str, dict[str, Any]]:
        """The accounts that may sign in."""

        return {name: row for name, row in self._kept_records().items() if not row.get("disabled")}

    def _change(self, username: str, update: Any, *, new: bool = False) -> Any:
        """Save a change to one account, as one step across every process.

        ``update`` is the fields to set, or a function that is given the
        account as it stands (and every account, for a rule such as "not the
        last admin") and returns ``(the whole new record, an answer)``. The
        function runs inside the lock, so two changes at once cannot both
        pass a check that only one of them should.
        """

        if self._root is None:
            raise AccountError("Accounts cannot be changed here: no place to keep the change.")
        name = username.strip().lower()
        store = store_for(self._root)
        with self._lock, store.exclusive("accounts"):
            changes = self._stored_changes(fresh=True)
            known = {**self._file_records(), **changes}
            if name in known and known[name].get("removed"):
                raise AccountError(
                    "That username belonged to an account that was removed. Choose another, "
                    "so the change log stays clear about who did what."
                    if new
                    else "This account was removed."
                )
            if new and name in known:
                raise AccountError("That username is already taken.")
            if not new and name not in known:
                raise AccountError("No such account.")
            base = changes.get(name) or {
                key: value for key, value in known.get(name, {}).items() if key != "username"
            }
            answer = None
            if callable(update):
                everyone = {key: {**row, "username": key} for key, row in known.items()}
                changes[name], answer = update(dict(base), everyone)
            else:
                changes[name] = {**base, **update}
            store.write(self._KEY, "route", json.dumps(changes, sort_keys=True))
            self._changes = (time.monotonic(), changes)
            return answer

    @staticmethod
    def _keep_an_admin(name: str, everyone: dict[str, dict[str, Any]], doing: str) -> None:
        """Refuse a change that would leave no admin who can sign in."""

        mine = everyone.get(name, {})
        if mine.get("role") != "admin" or mine.get("disabled"):
            return
        others = [
            key
            for key, row in everyone.items()
            if key != name
            and row.get("role") == "admin"
            and not row.get("disabled")
            and not row.get("removed")
        ]
        if not others:
            raise AccountError(f"This is the last admin account. It cannot be {doing}.")

    def create(self, username: str, name: str, role: str) -> dict[str, str]:
        """Add an account. Returns its first password and authenticator
        secret, which are shown once and kept nowhere in readable form."""

        key = username.strip().lower()
        if not _USERNAME.match(key):
            raise AccountError(
                "A username is 3 to 32 lowercase letters, digits, dots, dashes or underscores."
            )
        if role not in PERMISSIONS:
            raise AccountError("Unknown role.")
        password, secret = secrets.token_urlsafe(15), new_totp_secret()
        self._change(
            key,
            {
                "name": name.strip()[:80] or key,
                "role": role,
                "password_hash": hash_password(password),
                "totp_secret": secret,
                "disabled": False,
            },
            new=True,
        )
        return {"password": password, "totp_secret": secret}

    def reset_password(self, username: str) -> str:
        """Give an account a new random password, returned once."""

        password = secrets.token_urlsafe(15)
        self._change(username, {"password_hash": hash_password(password)})
        return password

    def set_password(self, username: str, current: str, new: str) -> None:
        """Change a person's own password. The current one must be right and
        the new one must pass the password rules."""

        key = username.strip().lower()
        record = self._records().get(key)
        if record is None or not verify_password(current, str(record["password_hash"])):
            raise AccountError("The current password is wrong.")
        problem = password_problem(new, key)
        if problem:
            raise AccountError(f"Choose another password: {problem}.")
        if verify_password(new, str(record["password_hash"])):
            raise AccountError("Choose a password you are not using now.")
        self._change(key, {"password_hash": hash_password(new)})

    def reset_code(self, username: str) -> str:
        """Give an account a new authenticator secret, returned once. The
        old one stops working at once, and so do its recovery codes: they
        belonged to the phone that is being replaced."""

        secret = new_totp_secret()
        self._change(username, {"totp_secret": secret, "recovery": None})
        return secret

    def set_role(self, username: str, role: str) -> str:
        """Change an account's role. Returns the role it had.

        What the person did under the old role stays as it was signed: each
        entry in the change log carries the name and role of the moment.
        """

        key = username.strip().lower()
        if role not in PERMISSIONS:
            raise AccountError("Unknown role.")

        def change(record: dict[str, Any], everyone: dict[str, dict[str, Any]]):
            before = str(record.get("role"))
            if before == role:
                raise AccountError("The account already has this role.")
            self._keep_an_admin(key, everyone, "given another role")
            return {**record, "role": role}, before

        return self._change(key, change)

    def remove(self, username: str, by: str = "") -> dict[str, Any]:
        """Remove an account for good. Returns what is kept of it.

        The password, the sign-in code secret and the recovery codes are
        deleted. The username, the printed name and the role stay on record,
        and the username can never be given to someone else: the change log
        names people by it.
        """

        key = username.strip().lower()

        def change(record: dict[str, Any], everyone: dict[str, dict[str, Any]]):
            self._keep_an_admin(key, everyone, "removed")
            kept = {
                "name": str(record.get("name") or key),
                "role": record.get("role"),
                "removed": True,
                "disabled": True,
                "removed_at": datetime.now(UTC).replace(microsecond=0).isoformat(),
                "removed_by": by.strip().lower()[:80] or None,
            }
            return kept, kept

        return self._change(key, change)

    def removed(self) -> list[dict[str, Any]]:
        """Accounts that were removed: who they were, and who removed them."""

        return [
            {
                "username": key,
                "name": str(row.get("name") or key),
                "role": row["role"],
                "removed_at": row.get("removed_at"),
                "removed_by": row.get("removed_by"),
            }
            for key, row in sorted(self._all_records().items())
            if row.get("removed")
        ]

    def new_recovery_codes(self, username: str, current: str) -> list[str]:
        """Make a person's own set of recovery codes, returned once. Any
        earlier set stops working. The current password must be right."""

        key = username.strip().lower()
        record = self._records().get(key)
        if record is None or not verify_password(current, str(record["password_hash"])):
            raise AccountError("The current password is wrong.")
        if not str(record.get("totp_secret") or "").strip():
            raise AccountError(
                "Recovery codes stand in for a sign-in code, and this account has none set up."
            )
        codes = [new_recovery_code() for _ in range(RECOVERY_CODES)]
        salt = secrets.token_bytes(16)
        kept = {
            "salt": salt.hex(),
            "hashes": sorted(_recovery_digest(code.replace("-", ""), salt) for code in codes),
        }
        self._change(key, {"recovery": kept})
        return codes

    def recovery_codes_left(self, username: str) -> int:
        record = self._records().get(username.strip().lower()) or {}
        return _recovery_left(record)

    def use_recovery_code(self, username: str, typed: str) -> int | None:
        """Use up one recovery code. Returns how many are left, or None when
        the code is not one of this person's unused codes."""

        key = username.strip().lower()
        cleaned = recovery_shape(typed)
        record = self._records().get(key) or {}
        if cleaned is None or _recovery_left(record) == 0 or self._root is None:
            return None
        try:
            digest = _recovery_digest(cleaned, bytes.fromhex(str(record["recovery"]["salt"])))
        except (ValueError, KeyError, TypeError):
            return None

        def change(now: dict[str, Any], _everyone: dict[str, dict[str, Any]]):
            kept = now.get("recovery") or {}
            hashes = [str(item) for item in kept.get("hashes") or []]
            # Looked for again inside the lock, so one code cannot be used
            # by two sign-ins at the same moment.
            match = next((item for item in hashes if hmac.compare_digest(item, digest)), None)
            if match is None:
                raise AccountError("not an unused code")
            hashes.remove(match)
            return {**now, "recovery": {**kept, "hashes": hashes}}, len(hashes)

        try:
            return self._change(key, change)
        except AccountError:
            return None

    def set_all_patients(self, username: str, all_patients: bool) -> None:
        """Let an account see every patient, or only the ones assigned to it."""

        key = username.strip().lower()
        role = self._kept_records().get(key, {}).get("role")
        if role is not None and role not in ASSIGNED_ROLES:
            raise AccountError("This role always sees all patients.")
        self._change(key, {"all_patients": bool(all_patients)})

    def set_disabled(self, username: str, disabled: bool) -> None:
        key = username.strip().lower()

        def change(record: dict[str, Any], everyone: dict[str, dict[str, Any]]):
            if disabled:
                self._keep_an_admin(key, everyone, "turned off")
            return {**record, "disabled": bool(disabled)}, None

        self._change(key, change)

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
        return _user(key, record)

    def totp_secret(self, username: str) -> str | None:
        """The account's authenticator secret, or None if it has none."""

        record = self._records().get(username.strip().lower()) or {}
        secret = str(record.get("totp_secret") or "").strip()
        return secret or None

    def note_failure(self, username: str) -> None:
        """Count a wrong sign-in code like a wrong password."""

        with self._lock:
            self._failures.setdefault(username.strip().lower(), []).append(time.monotonic())

    def accounts(self) -> list[dict[str, Any]]:
        """Every account, without its password hash or its secret."""

        return [
            {
                "username": key,
                "name": str(row.get("name") or key),
                "role": row["role"],
                "second_step": bool(str(row.get("totp_secret") or "").strip()),
                # How many unused recovery codes the person has. Never the codes.
                "recovery_codes": _recovery_left(row),
                "disabled": bool(row.get("disabled")),
                "sees_all": row["role"] not in ASSIGNED_ROLES or bool(row.get("all_patients")),
                # "file": as written in the accounts file. "screen": made or
                # changed from the accounts screen.
                "source": row["source"],
            }
            for key, row in sorted(self._kept_records().items())
        ]

    @property
    def editable(self) -> bool:
        return self._root is not None

    def get(self, username: str) -> User | None:
        record = self._records().get(username.lower())
        if record is None:
            return None
        return _user(username.lower(), record)


def _recovery_left(record: dict[str, Any]) -> int:
    kept = record.get("recovery")
    if not isinstance(kept, dict) or not str(record.get("totp_secret") or "").strip():
        return 0
    return len(kept.get("hashes") or [])


def _user(username: str, record: dict[str, Any]) -> User:
    name = str(record.get("name") or username)
    written_as: tuple[str, ...] = ()
    if record["role"] == "doctor":
        # Without a list, the account's own name is the one looked for.
        written_as = tuple(str(item) for item in record.get("prescriber_names") or [name])
    return User(
        username=username,
        name=name,
        role=record["role"],
        prescriber_names=written_as,
        all_patients=bool(record.get("all_patients")),
    )


def configured_secret() -> bytes | None:
    """The signing key from ``MEDEXTRACT_SECRET_FILE`` or ``MEDEXTRACT_SECRET``.

    A file is preferred: a value in the environment shows up in process
    listings and in ``docker inspect``.
    """

    secret_file = os.environ.get(SECRET_FILE_ENV)
    if secret_file:
        value = Path(secret_file).read_text(encoding="utf-8").strip()
        if len(value) < 32:
            raise RuntimeError(f"{SECRET_FILE_ENV} must hold at least 32 characters.")
        return value.encode("utf-8")
    configured = os.environ.get(SECRET_ENV)
    if configured:
        return configured.encode("utf-8")
    return None


def session_secret() -> bytes:
    """The signing key. Without a configured one it is random per process,
    so a restart signs everyone out."""

    return configured_secret() or secrets.token_bytes(32)


def idle_seconds() -> int:
    """How long a session may go without a request before it ends."""

    raw = os.environ.get(IDLE_ENV, "").strip()
    try:
        minutes = float(raw) if raw else float(IDLE_MINUTES)
    except ValueError as exc:
        raise RuntimeError(f"{IDLE_ENV} must be a number of minutes.") from exc
    if minutes <= 0:
        raise RuntimeError(f"{IDLE_ENV} must be more than zero.")
    return max(1, int(minutes * 60))


@dataclass(frozen=True)
class Session:
    """What a session cookie says, once its signature has been checked."""

    username: str
    sid: str
    issued: int
    seen: int
    expires: int


def issue_session(
    user: User,
    secret: bytes,
    *,
    now: float | None = None,
    renew: Session | None = None,
) -> str:
    """A signed session. With ``renew`` it is the same session seen again:
    same id, same sign-in time and same final expiry, new "last seen"."""

    at = int(now or time.time())
    payload = {
        "u": user.username,
        "sid": renew.sid if renew else secrets.token_urlsafe(12),
        "iat": renew.issued if renew else at,
        "seen": at,
        "exp": renew.expires if renew else at + SESSION_SECONDS,
    }
    body = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode()
    return f"{body}.{_sign(body, secret)}"


def open_session(
    token: str | None,
    secret: bytes,
    *,
    now: float | None = None,
    idle: int | None = None,
) -> Session | None:
    """The session in a token, or None when it is forged, expired or idle."""

    if not token or token.count(".") != 1:
        return None
    body, signature = token.split(".")
    if not hmac.compare_digest(signature, _sign(body, secret)):
        return None
    try:
        payload = json.loads(base64.urlsafe_b64decode(body.encode()))
        session = Session(
            username=str(payload["u"]),
            sid=str(payload["sid"]),
            issued=int(payload["iat"]),
            seen=int(payload["seen"]),
            expires=int(payload["exp"]),
        )
    except (ValueError, KeyError, TypeError):
        return None
    at = now or time.time()
    if session.expires < at:
        return None
    if at - session.seen > (idle_seconds() if idle is None else idle):
        return None
    return session


def read_session(token: str | None, secret: bytes, *, now: float | None = None) -> str | None:
    """Return the username in a valid session token that is not expired or idle."""

    session = open_session(token, secret, now=now)
    return session.username if session else None


class SessionEnds:
    """Sessions ended on the server: by signing out, or by an operator.

    The cookie is signed and carries its own times, so nothing needs storing
    for a session to work. Ending one is the exception. This keeps a short
    list, in the same store as review state, of what no longer counts: single
    sessions that signed out, and "everything before this moment" for one
    person or for everyone. Entries are dropped once the sessions they name
    would have expired anyway.
    """

    # Not a valid case id, so it can never collide with a case.
    _KEY = ".sessions"
    _CACHE_SECONDS = 5.0

    def __init__(self, root: Path | None = None) -> None:
        self._root = root
        self._lock = threading.Lock()
        self._cached: tuple[float, dict[str, Any]] | None = None

    def _load(self, *, fresh: bool = False) -> dict[str, Any]:
        if not fresh and self._cached and time.monotonic() - self._cached[0] < self._CACHE_SECONDS:
            return self._cached[1]
        found = store_for(self._root).read(self._KEY, "route")
        try:
            data = json.loads(found[0]) if found else {}
        except ValueError:
            data = {}
        state = {
            "all": int(data.get("all") or 0),
            "users": {str(k): int(v) for k, v in (data.get("users") or {}).items()},
            "sids": {str(k): int(v) for k, v in (data.get("sids") or {}).items()},
        }
        self._cached = (time.monotonic(), state)
        return state

    def _save(self, state: dict[str, Any], now: float) -> None:
        horizon = now - SESSION_SECONDS
        state["sids"] = {sid: exp for sid, exp in state["sids"].items() if exp >= now}
        state["users"] = {name: at for name, at in state["users"].items() if at >= horizon}
        store_for(self._root).write(self._KEY, "route", json.dumps(state, sort_keys=True))
        self._cached = (time.monotonic(), state)

    def ended(self, session: Session) -> bool:
        with self._lock:
            state = self._load()
        return (
            session.sid in state["sids"]
            or session.issued <= state["all"]
            or session.issued <= state["users"].get(session.username, 0)
        )

    def end(self, session: Session, *, now: float | None = None) -> None:
        """End one session. A copy of its cookie stops working."""

        # Read, change and write as one step, in this process and across
        # every other server process.
        with self._lock, store_for(self._root).exclusive("sessions"):
            state = self._load(fresh=True)
            state["sids"][session.sid] = session.expires
            self._save(state, now or time.time())

    def end_user(self, username: str, *, now: float | None = None) -> None:
        """End every session this person has open."""

        at = now or time.time()
        # Read, change and write as one step, in this process and across
        # every other server process.
        with self._lock, store_for(self._root).exclusive("sessions"):
            state = self._load(fresh=True)
            state["users"][username.strip().lower()] = int(at)
            self._save(state, at)

    def end_all(self, *, now: float | None = None) -> None:
        """End every open session."""

        at = now or time.time()
        # Read, change and write as one step, in this process and across
        # every other server process.
        with self._lock, store_for(self._root).exclusive("sessions"):
            state = self._load(fresh=True)
            state["all"] = int(at)
            self._save(state, at)


class UsedCodes:
    """Remembers the last sign-in code each person used, so it works once.

    A code is good for about a minute. Without this, someone who saw it typed
    could use it again inside that minute. Kept in the same store as review
    state, so every server process shares it.
    """

    _KEY = ".totp"

    def __init__(self, root: Path | None = None) -> None:
        self._root = root
        self._lock = threading.Lock()

    def use(self, username: str, step: int) -> bool:
        """Record that this person used the code for ``step``. False if that
        code, or a later one, was already used."""

        name = username.strip().lower()
        with self._lock, store_for(self._root).exclusive("totp"):
            found = store_for(self._root).read(self._KEY, "route")
            try:
                last = {str(k): int(v) for k, v in json.loads(found[0]).items()} if found else {}
            except (ValueError, AttributeError):
                last = {}
            if step <= last.get(name, 0):
                return False
            last[name] = step
            store_for(self._root).write(self._KEY, "route", json.dumps(last, sort_keys=True))
        return True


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
    addr: str | None = None,
) -> None:
    entry = {
        "ts": datetime.now(UTC).replace(microsecond=0).isoformat(),
        "user": (username or "")[:80] or None,
        "role": role,
        "action": action,
        "case_id": case_id,
        "page": page,
        "detail": detail,
    }
    if addr:
        # The network address a sign-in came from.
        entry["addr"] = addr[:64]
    with _LOG_LOCK:
        store_for(root).append("access", json.dumps(entry), case_id=case_id)


def recent_failed_sign_ins(
    root: Path | None, username: str, *, now: datetime | None = None, scan: int = 500
) -> int:
    """Failed sign-ins for this username in the last five minutes, from the
    access log, counted back to its last successful sign-in.

    The count each ``UserStore`` keeps lives in one process and is lost on a
    restart. The log is shared by every server process, so reading it makes
    the lock hold across all of them. At most ``scan`` entries are read, so a
    flood of bad sign-ins cannot make each new attempt slower and slower.
    """

    wanted = username.strip().lower()
    cutoff = (now or datetime.now(UTC)).timestamp() - _FAILURE_WINDOW
    count = 0
    for seen, line in enumerate(store_for(root).newest_first("access")):
        if seen >= scan:
            break
        try:
            entry = json.loads(line)
            at = datetime.fromisoformat(str(entry["ts"])).timestamp()
        except (ValueError, KeyError, TypeError):
            continue
        if at < cutoff:
            break
        if entry.get("user") != wanted:
            continue
        if entry.get("action") == "login":
            break
        if entry.get("action") == "login_failed":
            count += 1
    return count


def sign_in_locked(root: Path | None, store: UserStore, username: str) -> bool:
    """Whether this username has too many recent failures, in this process
    or in any other."""

    return store.locked(username) or recent_failed_sign_ins(root, username) >= _MAX_FAILURES


def read_access_log(root: Path | None = None, *, limit: int = 200) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for line in store_for(root).newest_first("access"):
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
