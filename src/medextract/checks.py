"""Checks a person settles by looking at the page.

The medication history, the packet check and the opioid view each raise
things for a person to look at. A reviewer can record "I checked this against
the page" on any one of them, and take that back. Only the audit log changes.
No value is touched, and a rule finding stays a finding.

A check is named by a key made from what it says. If a correction changes
what the check says, the key changes with it, so a settled check comes back
for another look.
"""

from __future__ import annotations

import hashlib
from typing import Any


def check_key(scope: str, page: int | None, text: str) -> str:
    """A stable name for one check: where it belongs, the page and the wording."""

    return hashlib.sha256(f"{scope}|{page or ''}|{text}".encode()).hexdigest()[:16]


def marked(key: str, settled: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """The key with who settled it and when, or open.

    ``cleared`` is true when a doctor cleared it as a warning, which also
    settles it. A reviewer's "I checked this" settles it without clearing it.
    """

    done = settled.get(key)
    cleared = bool(done and done.get("cleared"))
    return {
        "key": key,
        "settled": done is not None,
        "settled_by": done["by"] if done else None,
        "settled_at": done["at"] if done else None,
        "cleared": cleared,
        "cleared_by": (done.get("name") or done["by"]) if done and cleared else None,
        "cleared_reason": done.get("reason") if done and cleared else None,
    }
