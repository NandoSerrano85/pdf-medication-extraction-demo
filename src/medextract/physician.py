"""What only a doctor may do on a case.

A nurse or other clinical reviewer checks each value against the page. Three
calls are kept for the physician, because they rest on a licence the reviewer
does not hold:

* **Sign-off.** The final approval of the medication list, recorded with the
  doctor's name. It is refused while a value still waits for review. A value
  changed afterwards makes the sign-off out of date, and the screen says so
  until a doctor signs again.
* **Clearing a warning.** A reviewer can record "I checked this against the
  page" on a medication history or opioid warning. Only a doctor can clear
  one, and must give a reason. Only a doctor can put a cleared warning back.
* **Their own prescriptions.** A doctor sees the medications that name them
  as prescriber, across every case, and can confirm each one or dispute it.
  The answer is tied to the order as it reads now: if the name, dose,
  frequency, start date or prescriber is corrected later, the answer no
  longer applies and the order is open again.

Everything here is kept in the audit log and nowhere else, like every other
review decision. This is a demo of the workflow on synthetic records. It is
not an electronic signature under any regulation, and the account system
does not verify that a person holds a medical licence.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

from medextract.models import AuditEvent, Extraction, Medication

# Actions that change a value, so a sign-off given before them is out of date.
_VALUE_ACTIONS = frozenset(
    {"edit", "approve", "reject", "undo", "reset", "add_order", "cancel_order"}
)
_TITLES = frozenset({"dr", "doctor", "md", "do", "mbbs", "np", "pa", "rn", "phd", "prof"})
_WORD = re.compile(r"[a-z]+")
_ORDER_FIELDS = ("medication_name", "dose", "frequency", "start_date", "prescriber")


def _name_parts(name: str) -> list[str]:
    return [word for word in _WORD.findall(name.lower()) if word not in _TITLES]


def prescriber_match(written: str | None, names: tuple[str, ...]) -> str | None:
    """How a prescriber as written matches one of a doctor's names.

    ``"full"`` when the family name and the given name (or its initial)
    agree, ``"family"`` when the page gives only a family name, else None.
    A family-name match can be another doctor with the same name, which is
    one reason the doctor is asked to confirm or dispute.
    """

    wrote = _name_parts(written or "")
    if not wrote:
        return None
    best: str | None = None
    for name in names:
        own = _name_parts(name)
        if not own or own[-1] != wrote[-1]:
            continue
        if len(wrote) == 1 or len(own) == 1:
            best = best or "family"
            continue
        given, other = wrote[0], own[0]
        if given == other or (
            1 in (len(given), len(other)) and given[0] == other[0]
        ):
            return "full"
    return best


def _value(medication: Medication, field: str) -> str:
    cell = medication.field(field)  # type: ignore[arg-type]
    return cell.normalized or cell.raw or ""


def prescription_key(medication: Medication) -> str:
    """A name for one order as it reads now. A corrected value changes it."""

    text = "|".join([medication.id, *(_value(medication, field) for field in _ORDER_FIELDS)])
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def prescription_answers(events: list[AuditEvent]) -> dict[str, dict[str, Any]]:
    """The answers doctors have given and not taken back, by order key."""

    answers: dict[str, dict[str, Any]] = {}
    for event in events:
        if not event.check_key:
            continue
        if event.action in {"confirm_prescription", "dispute_prescription"}:
            answers[event.check_key] = {
                "standing": "confirmed" if event.action == "confirm_prescription" else "disputed",
                "by": event.reviewer,
                "name": event.signer_name or event.reviewer,
                "at": event.ts,
                "note": event.note,
            }
        elif event.action == "reopen_prescription":
            answers.pop(event.check_key, None)
    return answers


def prescriptions(
    extraction: Extraction, events: list[AuditEvent], names: tuple[str, ...] = ()
) -> list[dict[str, Any]]:
    """Each medication's prescriber answer, and whether it is this doctor's.

    A medication is listed when a doctor has answered for it or when it names
    the signed-in doctor (``names``).
    """

    answers = prescription_answers(events)
    rows = []
    for medication in extraction.medications:
        key = prescription_key(medication)
        match = prescriber_match(_value(medication, "prescriber"), names) if names else None
        answer = answers.get(key)
        if answer is None and match is None:
            continue
        rows.append(
            {
                "medication_id": medication.id,
                "key": key,
                "mine": match is not None,
                "match": match,
                "standing": answer["standing"] if answer else "open",
                "by": answer["by"] if answer else None,
                "name": answer["name"] if answer else None,
                "at": answer["at"] if answer else None,
                "note": answer["note"] if answer else None,
            }
        )
    return rows


def prescription_row(
    extraction: Extraction, medication: Medication, answer: dict[str, Any], *, title: str
) -> dict[str, Any]:
    """One line of a doctor's own list: the order, where it is, the answer."""

    return {
        **answer,
        "case_id": extraction.case_id,
        "case_title": title,
        "medication_name": _value(medication, "medication_name") or "Unnamed medication",
        "dose": _value(medication, "dose") or None,
        "frequency": _value(medication, "frequency") or None,
        "start_date": _value(medication, "start_date") or None,
        "prescriber": _value(medication, "prescriber"),
        "page": medication.prescriber.page or medication.source_page,
        "unreviewed": medication.review_required,
    }


def sign_off_state(
    events: list[AuditEvent], extraction: Extraction, *, open_warnings: int = 0
) -> dict[str, Any]:
    """Whether a doctor's sign-off stands on the medication list as it is now."""

    last: AuditEvent | None = None
    changes = 0
    for event in events:
        if event.action == "sign_off":
            last, changes = event, 0
        elif event.action == "withdraw_sign_off":
            last, changes = None, 0
        elif event.action in _VALUE_ACTIONS and last is not None:
            changes += 1
    waiting = sum(
        1
        for medication in extraction.medications
        for field in _ORDER_FIELDS
        if medication.field(field).review_required  # type: ignore[arg-type]
    )
    unconfirmed = sum(
        1
        for medication in extraction.medications
        for field in _ORDER_FIELDS
        if medication.field(field).human_status == "pending"  # type: ignore[arg-type]
    )
    return {
        "signed": last is not None and changes == 0,
        # A sign-off was given, then a value changed.
        "stale": last is not None and changes > 0,
        "changes_since": changes,
        "by": last.reviewer if last else None,
        "name": (last.signer_name or last.reviewer) if last else None,
        "at": last.ts if last else None,
        "note": last.note if last else None,
        # Values still waiting for a reviewer. Sign-off is refused until zero.
        "waiting": waiting,
        # Values no reviewer has confirmed or corrected. They are not flagged,
        # so they do not block a sign-off, but the count is written into it.
        "unconfirmed": unconfirmed,
        "medications": len(extraction.medications),
        # History and opioid warnings no doctor has cleared. They do not
        # block a sign-off, but the count is written into it.
        "open_warnings": open_warnings,
        "can_sign": waiting == 0 and len(extraction.medications) > 0,
    }


def open_warnings(history: dict[str, Any], opioids: dict[str, Any]) -> int:
    """History and opioid warnings that no doctor has cleared."""

    return sum(
        1
        for item in [
            *(check for drug in history["drugs"] for check in drug.get("checks", [])),
            *opioids.get("checks", []),
        ]
        if not item.get("cleared")
    )
