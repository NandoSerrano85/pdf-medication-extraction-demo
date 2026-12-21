"""A medication order a doctor writes in the app.

Every other medication on a packet was read from a page. This one was typed
by a signed-in doctor, so it has no page to cite and nothing was "read". It
joins the packet's medication list all the same, which means the written
rules, the opioid arithmetic, the medication history and the insurance and
pharmacy lists all see it like any other order.

Before an order is saved it is checked the way a careful colleague would:

* the name against the drug list and its near twins, and the dose against
  the usual range for that name (``medextract.nameguard``);
* the same drug already on the packet;
* every written rule, run on the list as it would read with the new order.
  Only what the new order adds is reported.

A warning does not refuse the order. The doctor is shown the warnings and
writes it anyway or goes back, and the change log keeps what was shown.

The order names the doctor who wrote it as prescriber and nobody else can
change it. This is a demo of the workflow on made-up records. It is not an
e-prescribing system: nothing is sent to a pharmacy, and the account system
does not verify that a person holds a licence.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

from medextract.clinical import evaluate_rules
from medextract.models import FIELDS, Extraction, FieldValue, Medication
from medextract.nameguard import check_name
from medextract.normalize import normalize_field

NOTE = "Written in the app by a doctor. Not read from a page, and not sent to a pharmacy."
_MAX = 120
# A typed dose that is only a number ("25", "2.5", "1/2") has lost its unit.
_BARE_NUMBER = re.compile(r"\s*\d[\d\s.,/]*")

_ASK = {
    "medication_name": "Give the medication's name.",
    "dose": "Give the dose with its unit, for example 25 mg.",
    "frequency": "Give how often it is taken, for example twice daily.",
    "start_date": "Give the start date as a date, for example 2026-01-31.",
}


NOTE_SENDING = (
    "Written in the app by a doctor. Not read from a page. It goes to the pharmacy only "
    "when a doctor presses Send to the pharmacy on the Insurance and pharmacy screen."
)


def _sending() -> bool:
    from medextract.outbound import sending_on

    return sending_on("pharmacy")


def clean_values(
    *, name: str, dose: str, frequency: str, start_date: str, prescriber: str
) -> dict[str, tuple[str, str]]:
    """Each typed value with its normal form, or ValueError naming the first
    one that cannot be used."""

    typed = {
        "medication_name": name,
        "dose": dose,
        "frequency": frequency,
        "start_date": start_date,
        "prescriber": prescriber,
    }
    cleaned: dict[str, tuple[str, str]] = {}
    for field in FIELDS:
        text = " ".join((typed[field] or "").split())[:_MAX]
        normal = normalize_field(field, text) if text else None
        if field == "dose" and _BARE_NUMBER.fullmatch(text or ""):
            normal = None
        if not text or normal is None:
            raise ValueError(_ASK.get(field, "The prescriber's name is missing."))
        cleaned[field] = (text, normal)
    return cleaned


def build_order(values: dict[str, tuple[str, str]]) -> Medication:
    """The medication as it joins the list: every value settled by the doctor
    who typed it, none of them cited to a page."""

    cells = {
        field: FieldValue(
            raw=text,
            normalized=normal,
            page=None,
            source_text=None,
            # "accepted" means read and cited. This was typed, so it keeps
            # the other verdict, and it is not waiting for anybody.
            validation_status="needs_review",
            review_required=False,
            reasons=[],
            human_status="edited",
        )
        for field, (text, normal) in values.items()
    }
    return Medication(
        id=f"order-{uuid.uuid4().hex[:10]}",
        **cells,
        source_text="",
        source_page=None,
        validation_status="needs_review",
        review_required=False,
    )


def order_line(medication: Medication) -> str:
    """One line for the change log: "lisinopril 10 mg once daily, from 2026-12-19"."""

    def value(field: str) -> str:
        cell = medication.field(field)  # type: ignore[arg-type]
        return cell.normalized or cell.raw or ""

    parts = (value("medication_name"), value("dose"), value("frequency"))
    line = " ".join(part for part in parts if part)
    start = value("start_date")
    return f"{line}, from {start}" if start else line


def written_ids(extraction: Extraction) -> set[str]:
    return {item.medication_id for item in extraction.written_orders}


def order_warnings(extraction: Extraction, order: Medication) -> list[dict[str, Any]]:
    """What a doctor should see before this order joins the packet."""

    warnings: list[dict[str, Any]] = []
    name = order.medication_name.normalized or ""
    dose = order.dose.normalized
    guard = check_name(name, dose)
    if guard["level"] == "warn" or not guard["on_list"]:
        warnings.append({"kind": "name", "title": "Name and dose", "message": guard["message"]})
    for other in extraction.medications:
        if other.medication_name.human_status == "rejected":
            continue
        if (other.medication_name.normalized or "").lower() == name.lower():
            brief = " ".join(
                part
                for part in (other.dose.normalized or other.dose.raw,
                             other.frequency.normalized or other.frequency.raw)
                if part
            )
            warnings.append(
                {
                    "kind": "same_drug",
                    "title": "Already on this packet",
                    "message": f"{name} is already on this packet"
                    + (f" ({brief})." if brief else "."),
                }
            )
            break
    before = {
        (item["rule_id"], item["message"])
        for item in evaluate_rules(extraction)["findings"]
        if item["status"] == "flag"
    }
    trial = extraction.model_copy(update={"medications": [*extraction.medications, order]})
    for item in evaluate_rules(trial)["findings"]:
        if item["status"] == "flag" and (item["rule_id"], item["message"]) not in before:
            warnings.append(
                {"kind": "rule", "title": item["rule_title"], "message": item["message"]}
            )
    return warnings


def orders_view(extraction: Extraction) -> dict[str, Any]:
    """Which medications on the packet were written in the app, and by whom."""

    return {
        "note": NOTE_SENDING if _sending() else NOTE,
        "items": [item.model_dump(mode="json") for item in extraction.written_orders],
    }
