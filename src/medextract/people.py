"""Who a packet connects: the patient, their doctors, the insurance, the pharmacy.

A packet is about one patient. Doctors wrote its orders, an insurer decides
the request and a pharmacy fills it. The screens are organized around those
connections, so this module reads them out of the packet in one place:

* **Patient**: the name, date of birth and record number written on the
  packet.
* **Doctors**: the provider who made the request and every prescriber read
  from a medication, each with the medications that are theirs.
* **Insurance**: the insurer and claim number when the packet names them, and
  how much of the insurance hand-off is ready to go.
* **Pharmacy**: how much of the pharmacy hand-off is ready to go.

Nothing is inferred. A name that is not written in the packet is absent, and
the screen says so. The patient's name is read by ``medextract.patientname``,
which also says when a person should check it, and a name a person chose
replaces the one that was read. Each written fact keeps its page and line so it can be
shown on the page like any other value. A doctor is matched across packets
by written name only. A patient has a record in ``medextract.patientindex``,
and the API replaces the ``key`` read here with the id of that record.
"""

from __future__ import annotations

import re
from typing import Any

from medextract.models import Extraction
from medextract.patientname import name_fact, name_key, read_patient

_MAX_VALUE = 120
# A header line may carry a second label after the first value
# ("Patient: Marisol Reyes. Member ID: SYN-48213."). The value stops there.
_NEXT_LABEL = re.compile(
    r"[.,;]?\s+(?:mrn|member id|claim (?:number|no\.?|#)|dob|date of birth|record number)\b.*$",
    re.IGNORECASE,
)

_BIRTH = ("dob", "date of birth")
_RECORD = ("mrn", "member id", "record number")
_CLAIM = ("claim number", "claim #", "claim no", "claim no.")
_REQUESTER = ("ordering provider", "requesting provider", "referring provider")
_INSURER = ("insurer", "insurance", "insurance carrier", "carrier", "payer", "health plan", "plan")


def people(
    extraction: Extraction, *, handoff: dict[str, Any] | None = None
) -> dict[str, Any]:
    """The patient, doctors, insurance and pharmacy of one packet."""

    reading = read_patient(extraction)
    name = name_fact(reading, extraction)
    record = _fact(extraction, _RECORD)
    claim = _fact(extraction, _CLAIM)
    decided = extraction.patient_decision is not None
    patient = {
        "key": patient_key(name["value"] if name else None),
        "name": name,
        "date_of_birth": _fact(extraction, _BIRTH),
        "record_number": record or claim,
        # The name needs a person: unclear in this packet and nobody has
        # chosen yet. A name close to another packet's patient is found
        # later, when the packets are compared (medextract.patientname).
        "check": bool(reading["reasons"]) and not decided,
        "decided": decided,
        # What the reader found, whatever a person chose since.
        "read": reading["name"]["value"] if reading["name"] else None,
    }
    recipients = {item["id"]: item for item in (handoff or {}).get("recipients", [])}
    return {
        "patient": patient,
        "doctors": _doctors(extraction),
        "insurance": {
            "insurer": _fact(extraction, _INSURER),
            "claim_number": claim,
            **_progress(recipients.get("insurance")),
        },
        "pharmacy": _progress(recipients.get("pharmacy")),
    }


def people_summary(extraction: Extraction, *, handoff: dict[str, Any] | None = None) -> dict:
    """The same connections without page citations, for the list of packets."""

    found = people(extraction, handoff=handoff)

    def value(fact: dict[str, Any] | None) -> str | None:
        return fact["value"] if fact else None

    return {
        "patient": {
            "key": found["patient"]["key"],
            "name": value(found["patient"]["name"]),
            "date_of_birth": value(found["patient"]["date_of_birth"]),
            "record_number": value(found["patient"]["record_number"]),
            "check": found["patient"]["check"],
            "decided": found["patient"]["decided"],
            "read": found["patient"]["read"],
        },
        "doctors": [
            {
                "key": doctor["key"],
                "name": doctor["name"],
                "requesting": doctor["requesting"],
                "medication_count": len(doctor["medication_ids"]),
                "needs_review": doctor["needs_review"],
            }
            for doctor in found["doctors"]
        ],
        "insurance": {
            "insurer": value(found["insurance"]["insurer"]),
            "claim_number": value(found["insurance"]["claim_number"]),
            "ready": found["insurance"]["ready"],
            "held": found["insurance"]["held"],
            "complete": found["insurance"]["complete"],
        },
        "pharmacy": found["pharmacy"],
    }


def patient_key(name: str | None) -> str | None:
    """One key for a written patient name, whatever its case or spacing."""

    return name_key(name)


def doctor_key(name: str | None) -> str | None:
    """One key for a doctor, with or without the title or credentials."""

    if not name:
        return None
    bare = re.sub(r"^\s*(?:dr|doctor)\b\.?\s*", "", name.strip(), flags=re.IGNORECASE)
    bare = re.sub(r",?\s*\b(?:md|do|np|pa|pa-c|aprn|rn)\b\.?\s*$", "", bare, flags=re.IGNORECASE)
    return " ".join(re.sub(r"[^a-z' \-]", " ", bare.lower()).split()) or None


def _doctors(extraction: Extraction) -> list[dict[str, Any]]:
    doctors: dict[str, dict[str, Any]] = {}

    def entry(name: str) -> dict[str, Any] | None:
        key = doctor_key(name)
        if not key:
            return None
        return doctors.setdefault(
            key,
            {
                "key": key,
                "name": " ".join(name.split()),
                "requesting": False,
                "page": None,
                "source_text": None,
                "medication_ids": [],
                "needs_review": 0,
            },
        )

    requester = _fact(extraction, _REQUESTER)
    if requester:
        found = entry(requester["value"])
        if found:
            found.update(
                requesting=True, page=requester["page"], source_text=requester["source_text"]
            )
    for medication in extraction.medications:
        cell = medication.prescriber
        if cell.human_status == "rejected" or medication.medication_name.human_status == "rejected":
            continue
        found = entry(cell.normalized or cell.raw or "")
        if not found:
            continue
        found["medication_ids"].append(medication.id)
        if medication.review_required:
            found["needs_review"] += 1
        if found["page"] is None:
            found["page"] = cell.page or medication.source_page
            found["source_text"] = cell.source_text or medication.source_text
    # The provider who made the request first, then by how many orders are theirs.
    return sorted(
        doctors.values(),
        key=lambda item: (not item["requesting"], -len(item["medication_ids"]), item["name"]),
    )


def _progress(packet: dict[str, Any] | None) -> dict[str, Any]:
    if not packet:
        return {"ready": 0, "held": 0, "complete": False}
    return {
        "ready": len(packet["ready"]),
        "held": len(packet["held"]),
        "complete": bool(packet["complete"]),
    }


def _fact(extraction: Extraction, aliases: tuple[str, ...]) -> dict[str, Any] | None:
    names = "|".join(re.escape(alias) for alias in sorted(aliases, key=len, reverse=True))
    pattern = re.compile(rf"^\s*(?:{names})\s*[:\-]\s*(?P<value>\S.*)$", re.IGNORECASE)
    for page in extraction.pages:
        for line in page.text.splitlines():
            match = pattern.match(line)
            if not match:
                continue
            value = _NEXT_LABEL.sub("", " ".join(match.group("value").split()))
            value = value.rstrip(" .,;")[:_MAX_VALUE]
            if value:
                return {"value": value, "page": page.page, "source_text": line.strip()[:300]}
    return None
