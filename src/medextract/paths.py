"""Locate the repository root and the directories the demo reads and writes."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Iterator
from pathlib import Path

from medextract.crypto import is_sealed, keyring

ROOT_ENV = "MEDEXTRACT_ROOT"


def repo_root() -> Path:
    """Return the demo root, which holds config/, data/, and schema/.

    ``MEDEXTRACT_ROOT`` wins so tests and containers can point at a checkout
    even when the package itself lives in site-packages.
    """

    override = os.environ.get(ROOT_ENV)
    if override:
        return Path(override).resolve()
    here = Path(__file__).resolve()
    candidate = here.parents[2]
    if (candidate / "config" / "pricing.yaml").is_file():
        return candidate
    cwd = Path.cwd()
    if (cwd / "config" / "pricing.yaml").is_file():
        return cwd
    raise FileNotFoundError(
        "Cannot find the demo root (config/pricing.yaml). Set MEDEXTRACT_ROOT."
    )


def config_dir() -> Path:
    return repo_root() / "config"


def schema_path() -> Path:
    return repo_root() / "schema" / "extraction.schema.json"


def samples_dir() -> Path:
    return repo_root() / "data" / "samples"


def ground_truth_dir() -> Path:
    return repo_root() / "data" / "ground_truth"


def inbox_dir() -> Path:
    """Where new PDFs are dropped. Its contents are not committed."""

    override = os.environ.get("MEDEXTRACT_INBOX")
    if override:
        return Path(override).resolve()
    return repo_root() / "data" / "inbox"


def fixtures_dir() -> Path:
    override = os.environ.get("MEDEXTRACT_FIXTURES")
    if override:
        return Path(override).resolve()
    return repo_root() / "data" / "fixtures"


def output_dir() -> Path:
    override = os.environ.get("MEDEXTRACT_OUTPUT")
    if override:
        return Path(override).resolve()
    return repo_root() / "outputs"


def review_dir() -> Path:
    override = os.environ.get("MEDEXTRACT_REVIEW")
    if override:
        return Path(override).resolve()
    return repo_root() / "data" / "review"


def reports_dir() -> Path:
    return repo_root() / "reports"


def _seal_context(path: Path) -> str:
    # A sealed file opens only under its own name in its own folder, so one
    # case's file cannot be passed off as another's.
    return f"file/{path.parent.name}/{path.name}"


def write_bytes_atomic(path: Path, data: bytes) -> None:
    """Write via a temp file and rename, so a reader never sees half a file.

    When a data key is configured (``MEDEXTRACT_DATA_KEY_FILE``) the file is
    encrypted before it touches the disk. Read it back with ``read_bytes`` or
    ``read_text``.
    """

    keys = keyring()
    if keys is not None:
        data = keys.seal(data, context=_seal_context(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def write_text_atomic(path: Path, text: str) -> None:
    write_bytes_atomic(path, text.encode("utf-8"))


def is_sealed_file(path: Path) -> bool:
    with path.open("rb") as handle:
        return is_sealed(handle.read(8))


def read_bytes(path: Path) -> bytes:
    """A file's contents, decrypted if it was stored encrypted.

    Plain files are returned as they are, so the committed samples and files
    written before a key was configured keep working.
    """

    data = path.read_bytes()
    if not is_sealed(data):
        return data
    keys = keyring()
    if keys is None:
        raise RuntimeError(
            f"{path.name} is encrypted and no data key is configured "
            "(MEDEXTRACT_DATA_KEY_FILE)."
        )
    return keys.open(data, context=_seal_context(path))


def read_text(path: Path) -> str:
    return read_bytes(path).decode("utf-8")


def seal_in_place(path: Path) -> bool:
    """Encrypt a file where it lies. False if it already was, or no key is set."""

    if keyring() is None or is_sealed_file(path):
        return False
    write_bytes_atomic(path, path.read_bytes())
    return True


def lines_from_end(path: Path, *, chunk_size: int = 64 * 1024) -> Iterator[str]:
    """Yield a text file's lines, last line first, without reading it all.

    The logs only grow, and every screen wants the newest few entries. Reading
    backward keeps that cost the same however long the log gets.
    """

    with path.open("rb") as handle:
        handle.seek(0, os.SEEK_END)
        position = handle.tell()
        tail = b""
        while position > 0:
            step = min(chunk_size, position)
            position -= step
            handle.seek(position)
            pieces = (handle.read(step) + tail).split(b"\n")
            # The first piece may be the end of a line that starts in the
            # chunk before this one. Hold it back until that chunk is read.
            tail = pieces[0]
            for piece in reversed(pieces[1:]):
                yield piece.decode("utf-8", errors="replace")
        yield tail.decode("utf-8", errors="replace")
