"""Read an uploaded file after the upload request has answered.

Reading a long scan can take longer than a browser or a
proxy will wait for one request. With ``background=1`` the upload stores the
file, answers at once, and the file is read by one worker, one file at a
time. The person's screen asks how it is going.

Every upload is read by that one worker, also one that waits for its answer.
Ten files sent at once are therefore read one after another, not ten at a
time. With ``MEDEXTRACT_READER=process`` the worker is a separate process
at a lower priority, so reading files cannot slow the server's answers to
the people using the screen. A reader that dies (out of memory on a huge
scan, say) fails that one file and is started again; the server stays up.

The state of each read is a small note beside the stored file, so every
server process sees it. It holds the case id, the name the file arrived with, who sent it, when,
and how it ended. It holds nothing from inside the file. The stored file and
its note are the queue: a server that starts finds the files an earlier one
had not read yet and reads them, so a restart in the middle of a thousand
uploads loses none of them. A file that was being read when the server
stopped twice is given up on, in case the file itself is what stops it.
"""

from __future__ import annotations

import json
import multiprocessing
import os
import re
import secrets
import threading
from collections.abc import Callable
from concurrent.futures import Executor, Future, ProcessPoolExecutor, ThreadPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from medextract.paths import read_text, write_text_atomic

STOPPED = "The server stopped while reading this file. Add it again."
# How many times a file is picked up again after a server stopped on it.
MAX_RESUMES = 2
# The screen is sent this many rows at most, and a count of the rest. Files
# that could not be read need a person, so more of those are sent. Of the
# files still waiting a few are enough: the packets to work on come next in
# the list and must not be pushed off the screen.
ROWS_ON_SCREEN = 25
READING_ROWS_ON_SCREEN = 3


def rows_for_screen(notes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The rows to send from ``waiting``: failures first, then a few still waiting."""

    failed = [note for note in notes if note.get("status") == "failed"][:ROWS_ON_SCREEN]
    reading = [note for note in notes if note.get("status") == "reading"]
    return [*failed, *reading[:READING_ROWS_ON_SCREEN]]
READER_ENV = "MEDEXTRACT_READER"
READER_NICE_ENV = "MEDEXTRACT_READER_NICE"
_DEFAULT_NICE = 10
_FILES_PER_READER = 500


def reader_kind() -> str:
    """``process`` or ``thread`` (the default), from ``MEDEXTRACT_READER``."""

    return "process" if os.environ.get(READER_ENV, "").strip().lower() == "process" else "thread"


def _start_reader() -> None:
    """Runs once in the reader process."""

    # People using the screen come first.
    try:
        os.nice(int(os.environ.get(READER_NICE_ENV) or _DEFAULT_NICE))
    except (OSError, ValueError, AttributeError):
        pass
    # A reader must not outlive its server, however the server ended.
    server = multiprocessing.parent_process()
    if server is not None:

        def leave_with_the_server() -> None:
            server.join()
            os._exit(0)

        threading.Thread(target=leave_with_the_server, name="watch-server", daemon=True).start()


def read_stored_file(target: str, case_id: str, outputs: str) -> int:
    """Read one stored upload and write its outputs. Returns the medication count.

    A plain function of plain values, so it can run in the reader process.
    """

    from medextract.pipeline import extract_pdf, write_outputs

    extraction = extract_pdf(Path(target), provider="offline", case_id=case_id)
    json_path = write_outputs(extraction, Path(outputs))
    # The case's line for the list is worked out here as well, not by the
    # server when someone next opens the list.
    from medextract import listline

    listline.save_for_new_case(extraction, json_path)
    return len(extraction.medications)


def note_path(inbox: Path, case_id: str) -> Path:
    return inbox / f".{case_id}.reading.json"


def new_packet_id() -> str:
    """A neutral id for a file added from the screen. It says nothing about the file."""

    return f"packet-{secrets.token_hex(6)}"


def name_path(inbox: Path, case_id: str) -> Path:
    return inbox / f".{case_id}.name.json"


def write_name(inbox: Path, case_id: str, name: str) -> None:
    """Keep the name the file arrived with, for people to read on the screen.

    The id, the stored file and every address use the neutral id. The name
    is kept here only, encrypted like the file when a data key is set.
    """

    write_text_atomic(name_path(inbox, case_id), json.dumps({"name": name}))


def read_name(inbox: Path, case_id: str) -> str | None:
    try:
        name = json.loads(read_text(name_path(inbox, case_id))).get("name")
    except (FileNotFoundError, ValueError, AttributeError):
        return None
    return name if isinstance(name, str) and name else None


def _now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def _alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


# Notes as last read, by path, with the file's change time. Thousands of
# files can be waiting, and the screen asks about them every few seconds.
_NOTES: dict[str, tuple[int, dict[str, Any]]] = {}


def read_note(inbox: Path, case_id: str) -> dict[str, Any] | None:
    """The note for one upload, or None."""

    path = note_path(inbox, case_id)
    try:
        changed = path.stat().st_mtime_ns
    except FileNotFoundError:
        _NOTES.pop(str(path), None)
        return None
    kept = _NOTES.get(str(path))
    if kept is not None and kept[0] == changed:
        return dict(kept[1])
    try:
        note = json.loads(read_text(path))
    except (FileNotFoundError, ValueError):
        return None
    if not isinstance(note, dict) or "case_id" not in note:
        return None
    if len(_NOTES) > 100_000:
        _NOTES.clear()
    _NOTES[str(path)] = (changed, note)
    return dict(note)


def _give_up(inbox: Path, note: dict[str, Any]) -> dict[str, Any]:
    stored = inbox / str(note.get("file") or "")
    if note.get("file") and stored.is_file():
        stored.unlink(missing_ok=True)
    name_path(inbox, str(note.get("case_id") or "")).unlink(missing_ok=True)
    note = {**note, "status": "failed", "detail": STOPPED, "ended": _now()}
    write_text_atomic(note_path(inbox, note["case_id"]), json.dumps(note))
    return note


def _note_ids(inbox: Path) -> list[str]:
    try:
        names = os.listdir(inbox)
    except (FileNotFoundError, NotADirectoryError):
        return []
    end = ".reading.json"
    return [name[1 : -len(end)] for name in names if name.startswith(".") and name.endswith(end)]


def take_over_stopped(inbox: Path) -> list[dict[str, Any]]:
    """The reads an earlier server left unfinished, now this server's to do.

    Called when a server starts. Each stored file that was still waiting is
    marked as this process's and returned, oldest first, to be queued again.
    A read that belongs to a live process, such as another worker, is left
    alone. One whose file is gone, or that has been picked up ``MAX_RESUMES``
    times already, is failed.
    """

    mine: list[dict[str, Any]] = []
    if not inbox.is_dir():
        return mine
    with _one_at_a_time(inbox):
        for case_id in _note_ids(inbox):
            note = read_note(inbox, case_id)
            if not note or note.get("status") != "reading":
                continue
            if _alive(int(note.get("pid") or 0)):
                continue
            resumes = int(note.get("resumes") or 0)
            stored = inbox / str(note.get("file") or "")
            if not note.get("file") or not stored.is_file() or resumes >= MAX_RESUMES:
                _give_up(inbox, note)
                continue
            note = {**note, "pid": os.getpid(), "resumes": resumes + 1}
            write_text_atomic(note_path(inbox, case_id), json.dumps(note))
            mine.append(note)
    return sorted(mine, key=lambda note: (str(note.get("started") or ""), note["case_id"]))


@contextmanager
def _one_at_a_time(inbox: Path):
    """Only one starting server looks for unfinished reads at a time."""

    try:
        import fcntl
    except ImportError:  # Windows: one process.
        yield
        return
    with (inbox / ".resume.lock").open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def waiting(inbox: Path) -> list[dict[str, Any]]:
    """Every upload that is still waiting to be read or has failed.

    Failures first, then oldest first. This is what the list on the screen
    shows beside the finished cases, so a person can leave the upload and see
    later how it went.
    """

    notes = []
    for case_id in _note_ids(inbox):
        note = read_note(inbox, case_id)
        if note and note.get("status") in ("reading", "failed"):
            notes.append(note)
    return sorted(
        notes,
        key=lambda note: (
            note.get("status") != "failed",
            str(note.get("started") or ""),
            note["case_id"],
        ),
    )


def dismiss(inbox: Path, case_id: str) -> bool:
    """Remove the note of a failed read. A read still going is left alone."""

    note = read_note(inbox, case_id)
    if note is None or note.get("status") != "failed":
        return False
    note_path(inbox, case_id).unlink(missing_ok=True)
    return True


class ReadQueue:
    """One worker that reads uploaded files in the order they came."""

    def __init__(self, inbox: Path, *, kind: str | None = None) -> None:
        self._inbox = inbox
        self.kind = kind or reader_kind()
        self._lock = threading.Lock()
        self._pool: Executor | None = None

    def _executor(self) -> Executor:
        # Made at the first upload, so a server nobody uploads to never
        # starts a second process.
        with self._lock:
            if self._pool is None:
                if self.kind == "process":
                    self._pool = ProcessPoolExecutor(
                        max_workers=1,
                        # A clean interpreter: nothing of the server's threads,
                        # sessions or open files is copied into the reader.
                        mp_context=multiprocessing.get_context("spawn"),
                        initializer=_start_reader,
                        # A fresh reader now and then, so nothing a file left
                        # behind in memory can build up over thousands.
                        max_tasks_per_child=_FILES_PER_READER,
                    )
                else:
                    self._pool = ThreadPoolExecutor(
                        max_workers=1, thread_name_prefix="medextract-read"
                    )
            return self._pool

    def submit(self, target: Path, case_id: str, outputs: Path) -> Future:
        """Queue one stored file. The future gives its medication count."""

        try:
            return self._executor().submit(
                read_stored_file, str(target), case_id, str(outputs)
            )
        except BrokenProcessPool:
            # The reader died on an earlier file. Start another for this one.
            with self._lock:
                self._pool = None
            return self._executor().submit(
                read_stored_file, str(target), case_id, str(outputs)
            )

    def start(
        self,
        *,
        case_id: str,
        file: str,
        by: str,
        name: str | None = None,
        outputs: Path,
        failed: Callable[[], None],
        done: Callable[[str | None], None],
        started: str | None = None,
        resumes: int = 0,
    ) -> dict[str, Any]:
        """Note the upload as being read and queue it.

        ``failed`` tidies up after a file that could not be read. ``done`` is
        called with None when it worked, or with the reason.
        """

        note = {
            "case_id": case_id,
            "file": file,
            "name": name or file,
            "by": by,
            "status": "reading",
            "started": started or _now(),
            "pid": os.getpid(),
            "resumes": resumes,
        }
        path = note_path(self._inbox, case_id)
        write_text_atomic(path, json.dumps(note))

        def finish(future: Future) -> None:
            if future.cancelled():
                # The server is stopping. The file and this note stay, and
                # the next server to start reads it.
                return
            exc = future.exception()
            if exc is not None:
                detail = f"This file could not be read: {self.reason(exc)}"
                try:
                    failed()
                finally:
                    ended = {**note, "status": "failed", "detail": detail, "ended": _now()}
                    write_text_atomic(path, json.dumps(ended))
                    done(detail)
                return
            # The case is in the list now, and that is the record that it is
            # ready. The note has done its job.
            path.unlink(missing_ok=True)
            done(None)

        self.submit(self._inbox / file, case_id, outputs).add_done_callback(finish)
        return note

    def reason(self, exc: BaseException) -> str:
        """Why a read failed, without the folder the server keeps files in."""

        if isinstance(exc, BrokenProcessPool):
            with self._lock:
                self._pool = None
            return "the reader stopped while reading it. Add it again"
        return str(exc).replace(f"{self._inbox}{os.sep}", "")[:200] or exc.__class__.__name__

    def close(self, *, wait: bool = True) -> None:
        """Stop the reader. Without ``wait``, files not started yet are left
        stored for the next server."""

        with self._lock:
            pool, self._pool = self._pool, None
        if pool is not None:
            pool.shutdown(wait=wait, cancel_futures=not wait)


def public(note: dict[str, Any]) -> dict[str, Any]:
    """What the screen is told about one upload."""

    return {
        "case_id": note["case_id"],
        "file": note.get("file"),
        "name": note.get("name") or note.get("file"),
        "by": note.get("by"),
        "status": note["status"],
        "detail": note.get("detail"),
        "started": note.get("started"),
        "ended": note.get("ended"),
    }


def remove_uploaded_by(
    inbox: Path, outputs: Path, reviews: Path, username: str, before: datetime
) -> int:
    """Remove every packet one account added from the screen before a moment.

    For clearing a bulk load of made-up files off a demo. The access log says
    who added what and when. The stored file, its name, its reading and any
    review copy go, and the removal is itself written to the access log. The
    moment makes it safe to leave the setting in place: what the same account
    adds afterwards is kept.
    """

    import shutil

    from medextract.auth import log_access, read_access_log

    removed = 0
    for entry in read_access_log(reviews, limit=10_000_000):
        case_id = entry.get("case_id") or ""
        if entry.get("action") != "upload" or entry.get("user") != username:
            continue
        if not re.fullmatch(r"packet-[0-9a-f]{12}", case_id):
            continue
        try:
            if datetime.fromisoformat(str(entry.get("ts"))) >= before:
                continue
        except ValueError:
            continue
        stored = [path for path in inbox.glob(f"{case_id}.*") if path.is_file()]
        if not stored and not (outputs / case_id).exists():
            continue
        for path in (*stored, name_path(inbox, case_id), note_path(inbox, case_id)):
            path.unlink(missing_ok=True)
        shutil.rmtree(outputs / case_id, ignore_errors=True)
        if reviews.is_dir():
            for path in reviews.glob(f"{case_id}.*"):
                path.unlink(missing_ok=True)
        removed += 1
    if removed:
        log_access(
            reviews, action="uploads_removed", username=None,
            detail=f"{removed} added by {username} before {before.isoformat()}",
        )  # fmt: skip
    return removed
