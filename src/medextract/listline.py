"""One case's line in the case list: its counts and who it connects.

Working the line out means running every rule on the case, which is the
slowest thing the list would otherwise do. It is done once, when the case is
read, and saved beside the reading as ``summary.json`` (encrypted like it).
The server reads that file and works the line out again only when the
reading, the review copy or the code has changed.

This lives apart from the server module so the process that reads uploads
can save the line too, without starting a server of its own.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from medextract import __version__
from medextract.clinical import evaluate_rules
from medextract.handoff import build_handoff
from medextract.models import FIELDS, Extraction
from medextract.paths import config_dir, write_text_atomic
from medextract.people import people_summary


def code_stamp() -> str:
    """Changes whenever the code or the rule files do, so saved counts from
    an older version are worked out again."""

    newest = 0
    for folder in (Path(__file__).parent, config_dir()):
        for path in folder.glob("*"):
            if path.suffix in {".py", ".yaml", ".txt"}:
                newest = max(newest, path.stat().st_mtime_ns)
    return f"{__version__}:{newest}"


def counts(
    extraction: Extraction, *, evaluate: Callable[[Extraction], dict] = evaluate_rules
) -> dict[str, Any]:
    findings = evaluate(extraction)
    return {
        "medication_count": len(extraction.medications),
        "needs_review": sum(1 for item in extraction.medications if item.review_required),
        # The flagged values inside those medications, so the list can
        # say "1 medication to review (2 values)" like the packet does.
        "flagged_values": sum(
            1
            for item in extraction.medications
            for name in FIELDS
            if item.field(name).review_required
        ),
        # Values no person has confirmed, changed or marked wrong.
        # A packet is finished when this reaches zero.
        "unconfirmed": sum(
            1
            for item in extraction.medications
            for name in FIELDS
            if item.field(name).human_status == "pending"
        ),
        "rule_flags": findings["flag_count"],
        # Who the packet connects, so the list can be grouped by patient,
        # doctor or insurer without opening every packet.
        **people_summary(extraction, handoff=build_handoff(extraction, findings=findings)),
        "mode": extraction.mode,
        "estimated_cost_usd": extraction.usage.estimated_cost_usd,
        "hypothetical": extraction.usage.hypothetical,
    }


def save(path: Path, key: list, line: dict[str, Any]) -> None:
    try:
        write_text_atomic(path, json.dumps({"key": key, "counts": line}))
    except (OSError, TypeError, ValueError):
        # The list still works from memory. Nothing else reads this file.
        pass


def save_for_new_case(extraction: Extraction, json_path: Path) -> None:
    """Save the line of a case that has just been read and has no review yet."""

    try:
        key = [json_path.stat().st_mtime_ns, None, code_stamp()]
        save(json_path.with_name("summary.json"), key, counts(extraction))
    except Exception:  # noqa: BLE001 - the server works it out when asked
        pass
