"""Pull the labeled header facts of a request (patient, provider, dates).

These are the ``Label: value`` lines at the top of a treatment request. Each
fact keeps the page and the line it was read from, so the adjuster screen can
link it the same way it links a medication. Nothing is inferred: a label that
is not written in the packet is simply absent.
"""

from __future__ import annotations

import re
from typing import Any

from medextract.models import Extraction
from medextract.patientname import patient_name_fact

_LABELS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Patient", ("patient", "patient name", "member")),
    ("Record number", ("mrn", "member id", "claim number", "claim #", "claim no")),
    ("Date of birth", ("dob", "date of birth")),
    ("Requesting provider", ("ordering provider", "requesting provider", "referring provider")),
    ("Request date", ("request date", "date of request", "referral date")),
    ("Diagnosis", ("diagnosis", "dx")),
)
_MAX_VALUE = 120


def case_facts(extraction: Extraction) -> list[dict[str, Any]]:
    facts: list[dict[str, Any]] = []
    for label, aliases in _LABELS:
        if label == "Patient":
            # Read every way a packet names its patient, and use the name a
            # person chose when there is one. See medextract.patientname.
            name = patient_name_fact(extraction)
            if name:
                facts.append(
                    {
                        "label": label,
                        "value": name["value"],
                        "page": name["page"],
                        "source_text": name["source_text"],
                    }
                )
            continue
        names = "|".join(re.escape(alias) for alias in aliases)
        pattern = re.compile(rf"^\s*(?:{names})\s*[:\-]\s*(?P<value>\S.*)$", re.IGNORECASE)
        found = _first(extraction, pattern)
        if found:
            value, page, line = found
            facts.append({"label": label, "value": value, "page": page, "source_text": line})
    return facts


def _first(extraction: Extraction, pattern: re.Pattern[str]) -> tuple[str, int, str] | None:
    for page in extraction.pages:
        for line in page.text.splitlines():
            match = pattern.match(line)
            if match:
                value = " ".join(match.group("value").split())[:_MAX_VALUE]
                return value, page.page, line.strip()[:300]
    return None
