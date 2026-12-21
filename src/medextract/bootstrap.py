"""Create the secrets the container stack needs, once, outside every image.

``docker compose up`` runs this first, in a container with no network. It
writes four folders, each a volume that only one service mounts:

- ``app``: the data encryption key, the session signing key, the database
  password for the app's role, the app's TLS certificate, and the accounts.
- ``db``: the database's TLS certificate and the passwords of its two roles.
- ``proxy``: the certificate browsers see.
- ``admin``: the certificate authority and the first passwords. No running
  service mounts this one.

Nothing here is ever baked into an image or written to a compose file. A file
that already exists is kept, so a restart never changes a key. Certificates
are the exception: one that is close to its end date is issued again.

For real patient data, replace these volumes with the host's key service and
secret manager. A key that sits on the same disk as the data it protects
only stops someone who gets the data without the disk.
"""

from __future__ import annotations

import argparse
import base64
import ipaddress
import os
import secrets
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from medextract.auth import hash_password, new_totp_secret

CA_DAYS = 5 * 365
LEAF_DAYS = 397
RENEW_WITHIN_DAYS = 30

# Accounts made on first start. Each gets a random password and a secret for
# an authenticator app, shown by `make stack-passwords` as
# "username  password  secret".
FIRST_ACCOUNTS = (
    ("adjuster", "First Adjuster", "adjuster"),
    ("nurse", "First Reviewer", "clinician"),
    # Rename this account to the doctor's own name, or list the names they
    # are written as under prescriber_names, so their prescriptions match.
    ("doctor", "First Doctor", "doctor"),
    ("admin", "First Admin", "admin"),
)


def new_key_line(key_id: str | None = None) -> str:
    """One line of a key file: an id, a colon, and 32 random bytes in base64."""

    key_id = key_id or datetime.now(UTC).strftime("k%Y%m%d%H%M%S")
    return f"{key_id}:{base64.b64encode(secrets.token_bytes(32)).decode()}\n"


def _write_secret(path: Path, text: str) -> bool:
    """Write a file only its owner can read. An existing file is left alone."""

    if path.exists():
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)
    return True


def _write_public(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if path.read_bytes() == data:
            return
        path.unlink()
    path.write_bytes(data)
    path.chmod(0o444)


def _write_private(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
    path.chmod(0o400)


def _own(folder: Path, uid: int, gid: int) -> None:
    """Hand a folder to the one service account that reads it."""

    for path in [folder, *folder.rglob("*")]:
        try:
            os.chown(path, uid, gid)
        except PermissionError:
            # Not running as root (tests, or a developer's shell). The files
            # are already owned by whoever ran this.
            return
    folder.chmod(0o500)


def _certificates():
    # Imported here so the rest of the package does not need the library.
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    return x509, hashes, serialization, ec, ExtendedKeyUsageOID, NameOID


def _pem_key(key) -> bytes:
    _, _, serialization, *_ = _certificates()
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )


def ensure_ca(admin: Path):
    """Load the stack's own certificate authority, or make it on first run."""

    x509, hashes, serialization, ec, _, NameOID = _certificates()
    key_path, cert_path = admin / "ca.key", admin / "ca.crt"
    if key_path.exists() and cert_path.exists():
        key = serialization.load_pem_private_key(key_path.read_bytes(), password=None)
        cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
        return key, cert
    key = ec.generate_private_key(ec.SECP384R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "medextract local CA")])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=CA_DAYS))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                key_cert_sign=True,
                crl_sign=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .sign(key, hashes.SHA384())
    )
    _write_private(key_path, _pem_key(key))
    _write_public(cert_path, cert.public_bytes(serialization.Encoding.PEM))
    return key, cert


def _needs_issue(cert_path: Path, key_path: Path, ca_cert, names: list[str]) -> bool:
    x509, *_ = _certificates()
    if not (cert_path.exists() and key_path.exists()):
        return True
    try:
        cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    except (ValueError, x509.ExtensionNotFound):
        return True
    have = {str(item.value) for item in san}
    if cert.issuer != ca_cert.subject or have != set(names):
        return True
    return cert.not_valid_after_utc - datetime.now(UTC) < timedelta(days=RENEW_WITHIN_DAYS)


def ensure_leaf(folder: Path, stem: str, names: list[str], ca_key, ca_cert) -> bool:
    """Issue ``<stem>.crt`` and ``<stem>.key`` for these host names if needed."""

    x509, hashes, serialization, ec, ExtendedKeyUsageOID, NameOID = _certificates()
    cert_path, key_path = folder / f"{stem}.crt", folder / f"{stem}.key"
    if not _needs_issue(cert_path, key_path, ca_cert, names):
        return False
    key = ec.generate_private_key(ec.SECP256R1())
    alt_names: list = []
    for name in names:
        try:
            alt_names.append(x509.IPAddress(ipaddress.ip_address(name)))
        except ValueError:
            alt_names.append(x509.DNSName(name))
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, names[0])]))
        .issuer_name(ca_cert.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=LEAF_DAYS))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.SubjectAlternativeName(alt_names), critical=False)
        .add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False
        )
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
            critical=False,
        )
        .sign(ca_key, hashes.SHA384())
    )
    _write_private(key_path, _pem_key(key))
    _write_public(cert_path, cert.public_bytes(serialization.Encoding.PEM))
    return True


def _first_accounts(app: Path, admin: Path) -> None:
    users = app / "users.yaml"
    if users.exists():
        return
    rows, shown = [], []
    for username, name, role in FIRST_ACCOUNTS:
        password = secrets.token_urlsafe(18)
        # The secret behind the six-digit sign-in code. It goes into an
        # authenticator app once and is shown with the first password.
        secret = new_totp_secret()
        rows.append(
            f"  - username: {username}\n"
            f"    name: {name}\n"
            f"    role: {role}\n"
            f"    password_hash: {hash_password(password)}\n"
            f"    totp_secret: {secret}\n"
        )
        shown.append(f"{username}  {password}  {secret}\n")
    _write_secret(users, "users:\n" + "".join(rows))
    notes = admin / "first-passwords.txt"
    if notes.exists():
        notes.chmod(0o600)
        notes.unlink()
    _write_secret(notes, "".join(shown))


def bootstrap(
    out: Path,
    *,
    public_names: list[str],
    app_uid: int = 10001,
    db_uid: int = 999,
    proxy_uid: int = 10002,
) -> None:
    app, db, proxy, admin = (out / name for name in ("app", "db", "proxy", "admin"))
    for folder in (app, db, proxy, admin):
        folder.mkdir(parents=True, exist_ok=True)
        folder.chmod(0o700)

    ca_key, ca_cert = ensure_ca(admin)
    _, _, serialization, *_ = _certificates()
    ca_pem = ca_cert.public_bytes(serialization.Encoding.PEM)
    for folder in (app, db, proxy):
        _write_public(folder / "ca.crt", ca_pem)

    ensure_leaf(db, "server", ["db"], ca_key, ca_cert)
    ensure_leaf(app, "app", ["app"], ca_key, ca_cert)
    ensure_leaf(proxy, "tls", public_names, ca_key, ca_cert)

    _write_secret(app / "data.key", new_key_line())
    _write_secret(app / "session.key", secrets.token_urlsafe(48) + "\n")

    # The app's database password is one secret read from two sides.
    password_file = db / "app-password"
    _write_secret(password_file, secrets.token_urlsafe(32) + "\n")
    _write_secret(db / "owner-password", secrets.token_urlsafe(32) + "\n")
    _write_secret(app / "db-password", password_file.read_text(encoding="utf-8"))

    # Backups are locked with a public key. The private half is made here
    # once and belongs off this machine.
    if not (app / "backup.pub").exists():
        from medextract.backup import new_key_pair

        private, public = new_key_pair()
        (admin / "backup.key").unlink(missing_ok=True)
        _write_secret(admin / "backup.key", private)
        _write_secret(app / "backup.pub", public)

    # The drop folder pair is the other way round: senders get the public
    # half (make stack-drop-key) and only the app can unlock what they send.
    if not (app / "drop.key").exists():
        from medextract.backup import new_key_pair

        private, public = new_key_pair()
        (admin / "drop.pub").unlink(missing_ok=True)
        _write_secret(app / "drop.key", private)
        _write_secret(admin / "drop.pub", public)

    _first_accounts(app, admin)

    _own(app, app_uid, app_uid)
    _own(db, db_uid, db_uid)
    _own(proxy, proxy_uid, proxy_uid)
    admin.chmod(0o700)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=Path("/out"))
    parser.add_argument(
        "--names",
        default=os.environ.get("MEDEXTRACT_TLS_NAMES", "localhost,127.0.0.1"),
        help="Host names and addresses people will type to reach the site",
    )
    parser.add_argument("--show-first-passwords", action="store_true")
    args = parser.parse_args(argv)
    if args.show_first_passwords:
        notes = args.out / "admin" / "first-passwords.txt"
        if not notes.is_file():
            print("No first passwords are stored. Start the stack once first.", file=sys.stderr)
            return 1
        sys.stdout.write(notes.read_text(encoding="utf-8"))
        return 0
    names = [name.strip() for name in args.names.split(",") if name.strip()]
    bootstrap(
        args.out,
        public_names=names,
        app_uid=int(os.environ.get("MEDEXTRACT_APP_UID", "10001")),
        db_uid=int(os.environ.get("MEDEXTRACT_DB_UID", "999")),
        proxy_uid=int(os.environ.get("MEDEXTRACT_PROXY_UID", "10002")),
    )
    print("Secrets are in place. Nothing secret was printed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
