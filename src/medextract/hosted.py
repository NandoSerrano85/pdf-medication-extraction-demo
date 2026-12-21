"""Start the review app on a host that ends HTTPS itself, such as Railway.

``docker compose up`` runs the hardened stack: its own proxy, certificates
and database. A platform host is different. It gives the service one public
HTTPS address, ends the encryption at its own edge, and passes plain HTTP to
the container on the port named by ``PORT``. This module is the start
command for that case::

    python -m medextract.hosted

It is for the demo, with synthetic packets only. Before the server listens it:

- gives the data folder (a volume, mounted as root) to the app's own account
  and stops being root, when the host started it as root;
- makes a session signing key and a data encryption key on the volume, once;
- writes the three accounts from passwords the owner set in the host's
  variables, and refuses to start with the published demo passwords, a short
  password, or none;
- turns on the HTTPS-only session cookie and tells the server that HTTPS ends
  at the host's edge (``MEDEXTRACT_TLS_AT_EDGE=1``).

The data key sits on the same volume as the data, so it only protects a copy
of the files taken without the key. That is acceptable for synthetic data and
not for patient records.
"""

from __future__ import annotations

import os
import secrets
import sys
from pathlib import Path

import yaml

from medextract.auth import hash_password
from medextract.bootstrap import new_key_line

DATA_ENV = "MEDEXTRACT_HOSTED_DATA"
PASSWORD_PREFIX = "MEDEXTRACT_PASSWORD_"
REMOVE_ENV = "MEDEXTRACT_REMOVE_UPLOADS"
MIN_PASSWORD = 12
# (username, shown name, role). The passwords come from the environment.
ACCOUNTS = (
    ("adjuster", "Avery Adjuster", "adjuster"),
    ("nurse", "Noor Nurse", "clinician"),
    ("admin", "Demo Admin", "admin"),
)
# Made only when its password variable is set, so a service that was set up
# before the account existed still starts. The doctor is the prescriber on
# two of the sample packets.
# The loader is for filling the demo with made-up patients: set its password,
# run scripts/load_demo.py, then remove the variable and the account is gone
# at the next start.
OPTIONAL_ACCOUNTS = (
    ("doctor", "Dr. Luis Ortega", "doctor"),
    ("loader", "Data Loader", "clinician"),
)
_PUBLISHED = {"adjuster-demo", "nurse-demo", "doctor-demo", "admin-demo"}


def account_passwords(environ: dict[str, str]) -> tuple[dict[str, str], list[str]]:
    """The password for each account, and why any of them cannot be used."""

    found: dict[str, str] = {}
    problems: list[str] = []
    optional = {username for username, _, _ in OPTIONAL_ACCOUNTS}
    for username, _, _ in (*ACCOUNTS, *OPTIONAL_ACCOUNTS):
        name = f"{PASSWORD_PREFIX}{username.upper()}"
        value = environ.get(name, "")
        if not value and username in optional:
            continue
        if not value:
            problems.append(f"set {name}")
        elif value in _PUBLISHED:
            problems.append(f"{name} is a published demo password: choose another")
        elif len(value) < MIN_PASSWORD:
            problems.append(f"{name} needs at least {MIN_PASSWORD} characters")
        else:
            found[username] = value
    if len(set(found.values())) < len(found):
        problems.append("give each account a different password")
    return found, problems


def _write_owner_only(path: Path, text: str, *, replace: bool) -> None:
    if path.exists():
        if not replace:
            return
        path.unlink()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)


def prepare(data: Path, passwords: dict[str, str]) -> dict[str, str]:
    """Make the folders, keys and accounts. Returns the settings for the server."""

    secret_dir = data / "secrets"
    for folder in (data / "outputs", data / "review", data / "inbox", secret_dir):
        folder.mkdir(parents=True, exist_ok=True)
    secret_dir.chmod(0o700)
    # Keys are made once and kept, so a restart signs nobody out and can
    # still open what an earlier run sealed.
    _write_owner_only(secret_dir / "session.key", secrets.token_urlsafe(48) + "\n", replace=False)
    _write_owner_only(secret_dir / "data.key", new_key_line(), replace=False)
    # Accounts are written again on every start, so changing a password
    # variable and restarting is all it takes to change a password.
    users = [
        {
            "username": username,
            "name": shown,
            "role": role,
            "password_hash": hash_password(passwords[username]),
            # The shared demo sign-ins see every made-up patient. An admin
            # can change that for one account on the Accounts screen, and
            # accounts made there see only the patients assigned to them.
            "all_patients": True,
        }
        for username, shown, role in (*ACCOUNTS, *OPTIONAL_ACCOUNTS)
        if username in passwords
    ]
    _write_owner_only(
        secret_dir / "users.yaml", yaml.safe_dump({"users": users}, sort_keys=False), replace=True
    )
    return {
        "MEDEXTRACT_OUTPUT": str(data / "outputs"),
        "MEDEXTRACT_REVIEW": str(data / "review"),
        "MEDEXTRACT_INBOX": str(data / "inbox"),
        "MEDEXTRACT_USERS": str(secret_dir / "users.yaml"),
        "MEDEXTRACT_SECRET_FILE": str(secret_dir / "session.key"),
        "MEDEXTRACT_DATA_KEY_FILE": str(secret_dir / "data.key"),
        "MEDEXTRACT_COOKIE_SECURE": "1",
        "MEDEXTRACT_TRUST_FORWARDED": "1",
        "MEDEXTRACT_TLS_AT_EDGE": "1",
        # The service sleeps and wakes often. The case list is made ready in
        # the background at each start.
        "MEDEXTRACT_WARM_LIST": "1",
        # One small machine serves the screen and reads the uploads. Reading
        # runs in its own process at a lower priority, so a batch of uploads
        # cannot hold up the people using the screen.
        "MEDEXTRACT_READER": "process",
    }


def drop_root(data: Path, uid: int) -> None:
    """Hand the data folder to the app's account and become that account.

    A platform volume is mounted as root, so the service has to start as root
    to use it. Nothing after this line runs as root.
    """

    if os.geteuid() != 0:
        return
    data.mkdir(parents=True, exist_ok=True)
    for path in [data, *data.rglob("*")]:
        os.chown(path, uid, uid, follow_symlinks=False)
    os.setgroups([])
    os.setgid(uid)
    os.setuid(uid)


def clear_uploads(data: Path, setting: str) -> int:
    """Remove a bulk load before the server starts, when the owner asked for it.

    The setting is an account and a moment, "loader,2026-12-18T21:00:00+00:00":
    packets that account added from the screen before then are removed. What
    it adds later stays, so the setting can be left in place.
    """

    username, _, moment = setting.partition(",")
    if not username.strip() or not moment.strip():
        return 0
    from datetime import datetime

    from medextract.uploads import remove_uploaded_by

    try:
        before = datetime.fromisoformat(moment.strip())
    except ValueError:
        print(f"warning: {REMOVE_ENV} has no readable time, nothing removed", file=sys.stderr)
        return 0
    if before.tzinfo is None:
        print(f"warning: {REMOVE_ENV} needs a time zone, nothing removed", file=sys.stderr)
        return 0
    removed = remove_uploaded_by(
        data / "inbox", data / "outputs", data / "review", username.strip(), before
    )
    print(f"removed {removed} packets added by {username.strip()} before {before.isoformat()}")
    return removed


def main() -> int:
    data = Path(os.environ.get(DATA_ENV) or "/data")
    passwords, problems = account_passwords(dict(os.environ))
    if problems:
        print(
            "error: the hosted demo will not start. First:\n  - " + "\n  - ".join(problems),
            file=sys.stderr,
        )
        return 2
    drop_root(data, int(os.environ.get("MEDEXTRACT_APP_UID") or 10001))
    os.environ.update(prepare(data, passwords))
    # The server and everything it starts have no use for the passwords.
    for username, _, _ in (*ACCOUNTS, *OPTIONAL_ACCOUNTS):
        os.environ.pop(f"{PASSWORD_PREFIX}{username.upper()}", None)

    clear_uploads(data, os.environ.get(REMOVE_ENV, ""))

    from medextract.cli import main as cli_main

    port = os.environ.get("PORT") or "8000"
    return cli_main(["serve", "--host", "0.0.0.0", "--port", port])


if __name__ == "__main__":
    raise SystemExit(main())
