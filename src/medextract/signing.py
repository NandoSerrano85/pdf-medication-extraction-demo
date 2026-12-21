"""A signature on every entry of the change log.

Each time a person confirms, changes, marks wrong, undoes, routes, settles a
check or starts over, the entry written to the audit log is signed. The
signature says who (account, printed name, role), when, what they did and to
which value, and it is tied to the entry before it on the same case.

What the signature is: a keyed hash (HMAC-SHA256) made by the server with a
key only the server holds. It shows that this server recorded the entry for
the account that was signed in, and that the entry has not been edited
since. Editing an entry, or removing or inserting one in the middle of a
case's log, shows up when the log is checked.

What it is not: a key held by the person. Someone with both the server's key
and write access to the log could forge an entry, and removing the newest
entries of a case leaves no trace in the file log (the database log has its
own chain, see ``medextract.store``).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from medextract.models import AuditEvent
from medextract.paths import review_dir

_PURPOSE = b"medextract/change-signature/v1"
KEY_FILE = "signing.key"

VALID = "valid"
UNSIGNED = "unsigned"
ALTERED = "altered"
OTHER_KEY = "other_key"
BROKEN_CHAIN = "broken_chain"

STATUS_TEXT = {
    VALID: "Signature checks out",
    UNSIGNED: "Not signed (recorded before signatures were added)",
    ALTERED: "Signature does not match: this entry was changed after it was signed",
    OTHER_KEY: "Signed with a different key, so it cannot be checked here",
    BROKEN_CHAIN: "An entry before this one was removed or added",
}


@dataclass(frozen=True)
class Signer:
    """The signed-in person an entry is signed for."""

    username: str
    name: str = ""
    role: str = ""


def signing_key(reviews: Path | None = None) -> bytes:
    """The server's key for change signatures.

    Derived from the data key file when there is one (the Docker stack), and
    otherwise from the configured secret, so every server process agrees and
    the key is never stored beside the log. The data key comes first because
    old keys stay in that file after a key change, so old signatures stay
    checkable. With neither (the local demo) a key file is made in the review
    folder, which keeps signatures checkable across restarts but protects
    nothing from someone who can read that folder.
    """

    from medextract.auth import configured_secret
    from medextract.crypto import keyring

    keys = keyring()
    if keys is not None:
        return keys.signing_key()
    secret = configured_secret()
    if secret:
        return hmac.new(secret, _PURPOSE, hashlib.sha256).digest()
    path = (reviews or review_dir()) / KEY_FILE
    for _attempt in range(2):
        try:
            value = bytes.fromhex(path.read_text(encoding="ascii").strip())
            if len(value) == 32:
                return value
        except FileNotFoundError:
            pass
        except ValueError:
            break
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            # Made whole under another name and linked into place, so a second
            # process never reads a half-written key or replaces this one.
            draft = path.with_name(f".{KEY_FILE}.{secrets.token_hex(6)}")
            fd = os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="ascii") as handle:
                handle.write(secrets.token_bytes(32).hex() + "\n")
            try:
                os.link(draft, path)
            except FileExistsError:
                pass
            finally:
                draft.unlink(missing_ok=True)
        except OSError as exc:
            raise RuntimeError(f"The signing key could not be written to {path}.") from exc
    raise RuntimeError(f"{path} does not hold a signing key. Remove it to make a new one.")


def key_id(key: bytes) -> str:
    """A short public name for a key, so a changed key is told from tampering."""

    return hashlib.sha256(b"key-id\x00" + key).hexdigest()[:8]


def _message(event: AuditEvent) -> bytes:
    body = {
        "v": 1,
        "id": event.id,
        "ts": event.ts,
        "case_id": event.case_id,
        "reviewer": event.reviewer,
        "signer_name": event.signer_name,
        "signer_role": event.signer_role,
        "action": event.action,
        "medication_id": event.medication_id,
        "field": event.field,
        "old_value": event.old_value,
        "new_value": event.new_value,
        "old_human_status": event.old_human_status,
        "new_human_status": event.new_human_status,
        "check_key": event.check_key,
        "prev": event.signature_prev or "",
    }
    if event.note is not None:
        # A doctor's reason for clearing a warning or disputing an order.
        # Left out when there is none, so entries signed before it existed
        # still check out.
        body["note"] = event.note
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def sign_event(
    event: AuditEvent, *, key: bytes, previous: str | None, signer: Signer | None = None
) -> AuditEvent:
    """The entry with its signer and signature filled in.

    ``previous`` is the signature of the newest entry already on this case,
    or nothing when there is none.
    """

    signed = event.model_copy(
        update={
            "signer_name": (signer.name if signer else None) or event.reviewer,
            "signer_role": (signer.role if signer else None) or None,
            "signature_prev": previous or "",
            "signature_key": key_id(key),
        }
    )
    digest = hmac.new(key, _message(signed), hashlib.sha256).hexdigest()
    return signed.model_copy(update={"signature": digest})


def signature_code(signature: str | None) -> str | None:
    """The short form people read out or compare: 3F9A-21BC-07DE."""

    if not signature:
        return None
    head = signature[:12].upper()
    return "-".join(head[i : i + 4] for i in range(0, len(head), 4))


def check_events(events: list[AuditEvent], *, key: bytes) -> list[str]:
    """One status for each entry of a single case, oldest first."""

    statuses: list[str] = []
    previous = ""
    mine = key_id(key)
    for event in events:
        if not event.signature:
            statuses.append(UNSIGNED)
            previous = ""
            continue
        if event.signature_key and event.signature_key != mine:
            status = OTHER_KEY
        else:
            expected = hmac.new(key, _message(event), hashlib.sha256).hexdigest()
            if not hmac.compare_digest(expected, event.signature):
                status = ALTERED
            elif (event.signature_prev or "") != previous:
                status = BROKEN_CHAIN
            else:
                status = VALID
        statuses.append(status)
        previous = event.signature
    return statuses


def summarize(statuses: list[str]) -> dict[str, Any]:
    """Counts for the line the screen and the record show."""

    problems = sum(1 for status in statuses if status in {ALTERED, BROKEN_CHAIN})
    unchecked = sum(1 for status in statuses if status == OTHER_KEY)
    signed = sum(1 for status in statuses if status != UNSIGNED)
    return {
        "entries": len(statuses),
        "signed": signed,
        "unsigned": len(statuses) - signed,
        "valid": sum(1 for status in statuses if status == VALID),
        "unchecked": unchecked,
        "problems": problems,
        "ok": problems == 0 and unchecked == 0,
    }
