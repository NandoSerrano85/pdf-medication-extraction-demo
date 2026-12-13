"""Locate the repository root and the directories the demo reads and writes."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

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


def write_text_atomic(path: Path, text: str) -> None:
    """Write via a temp file and rename, so a reader never sees half a file."""

    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
