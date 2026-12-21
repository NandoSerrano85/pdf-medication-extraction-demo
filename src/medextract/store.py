"""Where review edits, routing, and the two logs are kept.

Two homes, one interface:

- ``FileStore`` keeps them as files in the review folder. This is the local
  demo, unchanged.
- ``PostgresStore`` keeps them in the database from ``docker/db``. Every
  value is encrypted by ``medextract.crypto`` before it is sent, so the
  database, its backups and its logs only ever hold ciphertext. Cases are
  found by a keyed hash of the case id. Log entries are chained, so an entry
  that is removed or altered shows up in ``python -m medextract verify-log``.

The database is used when ``MEDEXTRACT_DATABASE_URL`` is set and the caller
has not asked for a specific folder.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Protocol

from medextract.crypto import KeyRing, SealError, keyring
from medextract.paths import lines_from_end, read_text, review_dir, write_text_atomic

DATABASE_ENV = "MEDEXTRACT_DATABASE_URL"
PASSWORD_FILE_ENV = "MEDEXTRACT_DATABASE_PASSWORD_FILE"

KINDS = ("review", "route")
STREAMS = ("audit", "access")
_ZERO = bytes(32)
_FILE_SUFFIX = {"review": ".json", "route": ".route.json"}


class Store(Protocol):
    def read(self, case_id: str, kind: str) -> tuple[str, float] | None:
        """The stored text and when it was saved (seconds since 1970)."""

    def write(self, case_id: str, kind: str, text: str) -> None: ...

    def delete(self, case_id: str, kind: str) -> None: ...

    def append(self, stream: str, line: str, *, case_id: str | None = None) -> None: ...

    def newest_first(self, stream: str, *, case_id: str | None = None) -> Iterator[str]:
        """Log entries, newest first. With a case id, entries that cannot be
        for that case may be left out, but the caller still checks each one."""

    def stamp(self, case_id: str, kind: str) -> float | None:
        """When this was last saved, or None. Cheap: nothing is decrypted."""

    def exclusive(self, name: str):
        """Hold a lock that every server process honours, for a read followed
        by a write. A context manager."""


class FileStore:
    """Plain files in one folder, as the demo has always kept them."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def path(self, case_id: str, kind: str) -> Path:
        return self.root / f"{case_id}{_FILE_SUFFIX[kind]}"

    def log_path(self, stream: str) -> Path:
        return self.root / f"{stream}.jsonl"

    def read(self, case_id: str, kind: str) -> tuple[str, float] | None:
        path = self.path(case_id, kind)
        if not path.is_file():
            return None
        return read_text(path), path.stat().st_mtime

    def write(self, case_id: str, kind: str, text: str) -> None:
        write_text_atomic(self.path(case_id, kind), text)

    def delete(self, case_id: str, kind: str) -> None:
        self.path(case_id, kind).unlink(missing_ok=True)

    def append(self, stream: str, line: str, *, case_id: str | None = None) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        with self.log_path(stream).open("a", encoding="utf-8") as handle:
            handle.write(line.rstrip("\n") + "\n")

    def stamp(self, case_id: str, kind: str) -> float | None:
        try:
            return self.path(case_id, kind).stat().st_mtime
        except FileNotFoundError:
            return None

    @contextmanager
    def exclusive(self, name: str):
        """A lock file beside the review files. The operating system frees it
        if the process holding it dies, so a crash cannot leave it stuck."""

        try:
            import fcntl
        except ImportError:  # Windows: one process, as before.
            yield
            return
        self.root.mkdir(parents=True, exist_ok=True)
        with (self.root / f".{name}.lock").open("a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)

    def newest_first(self, stream: str, *, case_id: str | None = None) -> Iterator[str]:
        path = self.log_path(stream)
        if not path.is_file():
            return
        yield from lines_from_end(path)


class PostgresStore:
    """Encrypted rows in PostgreSQL, over a verified TLS connection."""

    def __init__(self, url: str, keys: KeyRing, *, password: str | None = None) -> None:
        self._url = url
        self._password = password
        self._keys = keys
        self._local = threading.local()

    # -- connection ---------------------------------------------------------

    def _connect(self):
        import psycopg

        kwargs = {"password": self._password} if self._password else {}
        return psycopg.connect(self._url, connect_timeout=10, **kwargs)

    def _run(self, work):
        """Run ``work(connection)`` in one transaction. A dropped connection
        is opened again once; the transaction is all or nothing either way."""

        import psycopg

        for attempt in (1, 2):
            connection = getattr(self._local, "connection", None)
            if connection is None or connection.closed:
                connection = self._local.connection = self._connect()
            try:
                with connection.transaction():
                    return work(connection)
            except psycopg.OperationalError:
                connection.close()
                self._local.connection = None
                if attempt == 2:
                    raise

    # -- review state -------------------------------------------------------

    def _context(self, kind: str, ref: bytes) -> str:
        return f"review_state/{kind}/{ref.hex()}"

    def read(self, case_id: str, kind: str) -> tuple[str, float] | None:
        ref = self._keys.lookup(case_id)
        row = self._run(
            lambda c: c.execute(
                "SELECT payload, extract(epoch FROM updated_at)::float8 "
                "FROM review_state WHERE case_ref = %s AND kind = %s",
                (ref, kind),
            ).fetchone()
        )
        if row is None:
            return None
        text = self._keys.open(row[0], context=self._context(kind, ref)).decode("utf-8")
        return text, float(row[1])

    def write(self, case_id: str, kind: str, text: str) -> None:
        ref = self._keys.lookup(case_id)
        sealed = self._keys.seal(text.encode("utf-8"), context=self._context(kind, ref))
        self._run(
            lambda c: c.execute(
                "INSERT INTO review_state (case_ref, kind, payload) VALUES (%s, %s, %s) "
                "ON CONFLICT (case_ref, kind) DO UPDATE "
                "SET payload = EXCLUDED.payload, updated_at = now()",
                (ref, kind, sealed),
            )
        )

    def delete(self, case_id: str, kind: str) -> None:
        ref = self._keys.lookup(case_id)
        self._run(
            lambda c: c.execute(
                "DELETE FROM review_state WHERE case_ref = %s AND kind = %s", (ref, kind)
            )
        )

    def stamp(self, case_id: str, kind: str) -> float | None:
        ref = self._keys.lookup(case_id)
        row = self._run(
            lambda c: c.execute(
                "SELECT extract(epoch FROM updated_at)::float8 "
                "FROM review_state WHERE case_ref = %s AND kind = %s",
                (ref, kind),
            ).fetchone()
        )
        return float(row[0]) if row else None

    @contextmanager
    def exclusive(self, name: str):
        """A PostgreSQL advisory lock, held by this thread's connection. The
        database frees it if the connection drops."""

        key = f"mx-lock-{name}"
        self._run(lambda c: c.execute("SELECT pg_advisory_lock(hashtext(%s))", (key,)))
        try:
            yield
        finally:
            self._run(lambda c: c.execute("SELECT pg_advisory_unlock(hashtext(%s))", (key,)))

    # -- logs ---------------------------------------------------------------

    def append(self, stream: str, line: str, *, case_id: str | None = None) -> None:
        ref = self._keys.lookup(case_id) if case_id else None
        sealed = self._keys.seal(line.rstrip("\n").encode("utf-8"), context=f"event_log/{stream}")

        def work(connection) -> None:
            # One writer per stream at a time, so the chain has no forks.
            connection.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"mx-{stream}",))
            last = connection.execute(
                "SELECT mac FROM event_log WHERE stream = %s ORDER BY id DESC LIMIT 1",
                (stream,),
            ).fetchone()
            previous = bytes(last[0]) if last else _ZERO
            connection.execute(
                "INSERT INTO event_log (stream, case_ref, payload, prev_mac, mac) "
                "VALUES (%s, %s, %s, %s, %s)",
                (stream, ref, sealed, previous, self._keys.link(sealed, previous, stream=stream)),
            )

        self._run(work)

    def newest_first(self, stream: str, *, case_id: str | None = None) -> Iterator[str]:
        ref = self._keys.lookup(case_id) if case_id else None
        before: int | None = None
        while True:
            rows = self._run(
                lambda c, before=before: c.execute(
                    "SELECT id, payload FROM event_log WHERE stream = %s "
                    "AND (%s::bytea IS NULL OR case_ref = %s) "
                    "AND (%s::bigint IS NULL OR id < %s) ORDER BY id DESC LIMIT 200",
                    (stream, ref, ref, before, before),
                ).fetchall()
            )
            if not rows:
                return
            for row_id, payload in rows:
                before = row_id
                yield self._keys.open(payload, context=f"event_log/{stream}").decode("utf-8")

    def verify(self, stream: str) -> tuple[int, list[str]]:
        """Walk a log from its first entry. Return how many entries there are
        and every problem found: a broken link, an altered entry, a gap."""

        problems: list[str] = []
        count, previous, after = 0, _ZERO, 0
        while True:
            rows = self._run(
                lambda c, after=after: c.execute(
                    "SELECT id, payload, prev_mac, mac FROM event_log "
                    "WHERE stream = %s AND id > %s ORDER BY id LIMIT 500",
                    (stream, after),
                ).fetchall()
            )
            if not rows:
                return count, problems
            for row_id, payload, prev_mac, mac in rows:
                after, count = row_id, count + 1
                payload, prev_mac, mac = bytes(payload), bytes(prev_mac), bytes(mac)
                if prev_mac != previous:
                    problems.append(f"entry {row_id}: an entry before it is missing or changed")
                try:
                    expected = self._keys.link(payload, prev_mac, stream=stream)
                    self._keys.open(payload, context=f"event_log/{stream}")
                except SealError as exc:
                    problems.append(f"entry {row_id}: {exc}")
                else:
                    if expected != mac:
                        problems.append(f"entry {row_id}: its chain value does not match")
                previous = mac


_STORES_LOCK = threading.Lock()
_DATABASE_STORE: tuple[str, PostgresStore] | None = None


def database_store() -> PostgresStore | None:
    """The database store, when one is configured."""

    global _DATABASE_STORE
    url = os.environ.get(DATABASE_ENV)
    if not url:
        return None
    with _STORES_LOCK:
        if _DATABASE_STORE is None or _DATABASE_STORE[0] != url:
            keys = keyring()
            if keys is None:
                raise RuntimeError(
                    f"{DATABASE_ENV} is set but MEDEXTRACT_DATA_KEY_FILE is not. "
                    "The database only ever stores encrypted values."
                )
            password = None
            password_file = os.environ.get(PASSWORD_FILE_ENV)
            if password_file:
                password = Path(password_file).read_text(encoding="utf-8").strip()
            _DATABASE_STORE = (url, PostgresStore(url, keys, password=password))
        return _DATABASE_STORE[1]


def store_for(root: Path | None = None) -> Store:
    """The store behind a review folder.

    The default folder means "wherever this deployment keeps review state",
    which is the database when one is configured. Any other folder was asked
    for by name (tests, a second demo), so it stays a folder.
    """

    default = review_dir()
    if root is None or root == default:
        database = database_store()
        if database is not None:
            return database
    return FileStore(root or default)
