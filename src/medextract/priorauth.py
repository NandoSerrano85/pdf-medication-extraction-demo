"""Prepare a prior authorization request to the patient's insurer.

Some medications are only covered once the insurer agrees beforehand. The
practice asks with a request that says who the patient is, what was ordered
and by whom, the diagnosis, why this medication is needed and what was tried
first. Most of that is already on the packet. This module gathers it for one
medication, and a nurse or doctor adds the three things a packet cannot say:
how urgent it is, the reason, and what was tried before.

The request is a document to review, download or copy. **Nothing is sent.**
There is no connection to any insurer, and the layout is this demo's reading
of what such a request carries, not a payer's form.

Only what the person typed is stored (``Extraction.prior_auths`` on the
review copy). Everything else is read from the packet each time the request
is shown, so a corrected value shows up at once. The request is tied to the
order as it read when it was prepared: if the name, dose, frequency, start
date or prescriber changes afterwards, the request is out of date, it can no
longer be downloaded, and the screen asks for it to be prepared again.

A request cannot be prepared while a value the insurer needs is still
waiting for review or is missing. That is the same rule as the insurance
hand-off list (``medextract.handoff``).
"""

from __future__ import annotations

import io
import re
from typing import Any

from medextract.handoff import RECIPIENTS, _hold_reasons
from medextract.models import Extraction, Medication, PriorAuth
from medextract.physician import prescription_key

NOTE = (
    "Nothing is sent from this screen. A prepared request is a document to review, "
    "download or copy. Its layout is illustrative, not an insurer's form."
)
# The same two lines where the owner has set up sending to the insurer
# (medextract.outbound).
NOTE_SENDING = (
    "A prepared request goes to the insurer only when someone presses Send to the "
    "insurance on the Insurance and pharmacy screen. Its layout is illustrative, not "
    "an insurer's form."
)
NOTICE = "Made-up practice record, not a real patient. Prepared for review. "
URGENCY = {
    "standard": "Standard",
    "urgent": "Urgent: waiting could seriously harm the patient",
}
ROLE_LABELS = {"clinician": "nurse", "doctor": "doctor"}
MAX_REASON = 1000
MAX_LINE = 300
# What a blank line says when the value is one a person types, not one the
# packet gives.
_BLANK = {"Tried before": "Not given", "Quantity and supply": "Not given"}
_INSURANCE_RULES = frozenset(RECIPIENTS["insurance"]["rule_types"])


def _sending() -> bool:
    # Imported here: medextract.outbound reads the review log, which this
    # module's callers import first.
    from medextract.outbound import sending_on

    return sending_on("insurance")


def clean_request(
    *, urgency: str, reason: str, tried: str, diagnosis: str, quantity: str
) -> dict[str, str]:
    """What the person typed, tidied, or ValueError saying what is missing."""

    if urgency not in URGENCY:
        raise ValueError("Choose standard or urgent.")
    reason = " ".join(reason.split())[:MAX_REASON]
    if len(reason) < 10:
        raise ValueError("Say why the patient needs this medication, in a sentence.")
    return {
        "urgency": urgency,
        "reason": reason,
        "tried": " ".join(tried.split())[:MAX_REASON],
        "diagnosis": " ".join(diagnosis.split())[:MAX_LINE],
        "quantity": " ".join(quantity.split())[:MAX_LINE],
    }


def hold_reasons(medication: Medication) -> list[str]:
    """Why a request cannot be prepared for this medication yet."""

    if medication.medication_name.human_status == "rejected":
        return ["A reviewer marked this as not a medication on the packet"]
    return _hold_reasons(medication, RECIPIENTS["insurance"])


def _value(medication: Medication, field: str) -> str:
    cell = medication.field(field)  # type: ignore[arg-type]
    if cell.human_status == "rejected":
        return ""
    return cell.normalized or cell.raw or ""


def _fact(found: dict[str, Any] | None) -> str:
    return (found or {}).get("value") or ""


def _detail_line(detail: dict[str, Any] | None) -> str:
    """Quantity, days supply and refills as read from the order's line."""

    if not detail:
        return ""
    parts = []
    if detail.get("quantity"):
        parts.append(f"quantity {detail['quantity']}")
    if detail.get("days_supply"):
        parts.append(f"{detail['days_supply']} days supply")
    if detail.get("refills") is not None and detail.get("refills") != "":
        parts.append(f"{detail['refills']} refills")
    return ", ".join(parts)


def _rule_lines(medication_id: str, findings: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Rule findings that name this medication: what supports the request,
    and the flags the insurer would see."""

    kinds = {rule["id"]: rule["type"] for rule in findings.get("rules", [])}
    met: list[str] = []
    flags: list[str] = []
    for item in findings.get("findings", []):
        if kinds.get(item["rule_id"]) not in _INSURANCE_RULES:
            continue
        if not any(e.get("medication_id") == medication_id for e in item.get("evidence", [])):
            continue
        line = f"{item['rule_title']}: {item['message']}"
        if item["status"] == "flag":
            flags.append(line)
        elif item["status"] == "met" and kinds.get(item["rule_id"]) == "step_therapy":
            met.append(line)
    return met, flags


def prior_auth_view(
    extraction: Extraction,
    *,
    findings: dict[str, Any],
    facts: list[dict[str, Any]],
    people: dict[str, Any],
    order_details: dict[str, Any],
    sign_off: dict[str, Any],
    title: str,
) -> dict[str, Any]:
    """For every medication on the packet: whether a request can be prepared,
    what it would be filled in with, and the request itself once prepared."""

    saved = {item.medication_id: item for item in extraction.prior_auths}
    written = {item.medication_id: item for item in extraction.written_orders}
    by_label = {fact["label"]: fact["value"] for fact in facts}
    insurer = _fact(people["insurance"].get("insurer"))
    claim = _fact(people["insurance"].get("claim_number"))
    patient = people["patient"]
    header = {
        "patient": _fact(patient.get("name")),
        "date_of_birth": _fact(patient.get("date_of_birth")),
        "record_number": _fact(patient.get("record_number")),
        "insurer": insurer,
        "claim_number": claim,
        "requesting_provider": by_label.get("Requesting provider", ""),
        "diagnosis": by_label.get("Diagnosis", ""),
    }
    missing = [
        label
        for label, key in (
            ("the patient's name", "patient"),
            ("date of birth", "date_of_birth"),
            ("record or member number", "record_number"),
            ("the insurer's name", "insurer"),
        )
        if not header[key]
    ]
    items = []
    for medication in extraction.medications:
        if medication.medication_name.human_status == "rejected":
            continue
        request = saved.get(medication.id)
        held = hold_reasons(medication)
        detail = order_details.get("items", {}).get(medication.id)
        current = request is not None and request.order_key == prescription_key(medication)
        item: dict[str, Any] = {
            "medication_id": medication.id,
            "medication_name": _value(medication, "medication_name") or "Unnamed medication",
            "status": "none" if request is None else "prepared" if current else "out_of_date",
            "held": held,
            # What the form starts with.
            "start": {
                "diagnosis": (request.diagnosis if request else "") or header["diagnosis"],
                "quantity": (request.quantity if request else "") or _detail_line(detail),
                "reason": request.reason if request else "",
                "tried": request.tried if request else "",
                "urgency": request.urgency if request else "standard",
            },
            "request": None,
        }
        if request is not None:
            item["request"] = {
                "by": request.by,
                "name": request.by_name or request.by,
                "role": request.by_role,
                "at": request.at,
                "urgency": request.urgency,
            }
            if current and not held:
                document = _document(
                    extraction, medication, request, header=header, findings=findings,
                    written=written.get(medication.id), sign_off=sign_off, title=title,
                )  # fmt: skip
                item["document"] = document
                item["text"] = request_text(document)
        items.append(item)
    return {
        "case_id": extraction.case_id,
        "note": NOTE_SENDING if _sending() else NOTE,
        "missing": missing,
        "prepared": sum(1 for item in items if item["status"] == "prepared" and not item["held"]),
        "items": items,
    }


def _document(
    extraction: Extraction,
    medication: Medication,
    request: PriorAuth,
    *,
    header: dict[str, str],
    findings: dict[str, Any],
    written: Any,
    sign_off: dict[str, Any],
    title: str,
) -> dict[str, Any]:
    """The request as sections of labelled lines. The screen, the text copy
    and the PDF are all drawn from this, so they cannot disagree."""

    met, flags = _rule_lines(medication.id, findings)
    role = ROLE_LABELS.get(request.by_role or "", request.by_role or "")
    who = (request.by_name or request.by) + (f" ({role})" if role else "")
    page = medication.source_page or medication.medication_name.page
    if written is not None:
        source = f"Order written in the app by {written.by_name or written.by}, {written.at[:10]}"
    elif page:
        source = f"Read from page {page} of {extraction.source_file}"
    else:
        source = f"Read from {extraction.source_file}"
    if sign_off.get("signed"):
        doctor = sign_off.get("name") or sign_off.get("by")
        signed = f"Signed off by {doctor}, {str(sign_off.get('at'))[:10]}"
    else:
        signed = "Not signed off by a doctor"
    sections = [
        {
            "heading": "Request",
            "lines": [
                ("Urgency", URGENCY[request.urgency]),
                ("Prepared by", who),
                ("Prepared on", request.at[:10]),
            ],
        },
        {
            "heading": "Patient",
            "lines": [
                ("Name", header["patient"]),
                ("Date of birth", header["date_of_birth"]),
                ("Record or member number", header["record_number"]),
            ],
        },
        {
            "heading": "Insurance",
            "lines": [("Insurer", header["insurer"]), ("Claim number", header["claim_number"])],
        },
        {
            "heading": "Prescriber",
            "lines": [
                ("Prescriber", _value(medication, "prescriber")),
                ("Requesting provider", header["requesting_provider"]),
            ],
        },
        {
            "heading": "Medication requested",
            "lines": [
                ("Medication", _value(medication, "medication_name")),
                ("Dose", _value(medication, "dose")),
                ("Frequency", _value(medication, "frequency")),
                ("Start date", _value(medication, "start_date")),
                ("Quantity and supply", request.quantity),
            ],
        },
        {
            "heading": "Clinical information",
            "lines": [
                ("Diagnosis", request.diagnosis or header["diagnosis"]),
                ("Why this medication is needed", request.reason),
                ("Tried before", request.tried),
                *(("On the medication list", line) for line in met),
            ],
        },
        {
            "heading": "Where this comes from",
            "lines": [
                ("Order", source),
                ("Medication list", signed),
                *(("Rule flag to mention", line) for line in flags),
            ],
        },
    ]
    return {
        "title": "Prior authorization request",
        "packet": title,
        "medication_id": medication.id,
        "medication_name": _value(medication, "medication_name"),
        "notice": NOTICE
        + (
            "This copy was downloaded or copied. The send log on the packet says "
            "whether the request was also sent to the insurer."
            if _sending()
            else "Not sent to anyone by this software."
        ),
        "sections": [
            {
                "heading": section["heading"],
                "lines": [
                    {"label": label, "value": value or _BLANK.get(label, "Not on the packet")}
                    for label, value in section["lines"]
                ],
            }
            for section in sections
        ],
    }


def request_text(document: dict[str, Any]) -> str:
    """The request as plain text, for pasting into a portal or a fax cover."""

    out = [document["title"].upper(), document["notice"], ""]
    for section in document["sections"]:
        out.append(section["heading"])
        out.extend(f"  {line['label']}: {line['value']}" for line in section["lines"])
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def request_pdf(document: dict[str, Any]) -> bytes:
    """The request as a one-page printable document."""

    from xml.sax.saxutils import escape

    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import inch
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    styles = getSampleStyleSheet()
    body = ParagraphStyle("body", parent=styles["BodyText"], fontSize=9.5, leading=12.5)
    label = ParagraphStyle("label", parent=body, textColor=colors.HexColor("#555555"))
    small = ParagraphStyle("small", parent=body, fontSize=8, leading=10, textColor=colors.grey)
    head = ParagraphStyle("head", parent=styles["Heading3"], fontSize=11, spaceBefore=8)
    story: list[Any] = [
        Paragraph(escape(document["notice"]), small),
        Paragraph(escape(document["title"]), styles["Title"]),
        Paragraph(escape(f"Packet: {document['packet']}"), small),
    ]
    for section in document["sections"]:
        story.append(Paragraph(escape(section["heading"]), head))
        rows = [
            [Paragraph(escape(line["label"]), label), Paragraph(escape(line["value"]), body)]
            for line in section["lines"]
        ]
        table = Table(rows, colWidths=[2.1 * inch, 5.1 * inch])
        table.setStyle(
            TableStyle(
                [
                    ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#cccccc")),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 2),
                    ("TOPPADDING", (0, 0), (-1, -1), 3),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ]
            )
        )
        story.append(table)
    story += [Spacer(1, 10), Paragraph(escape(NOTE_SENDING if _sending() else NOTE), small)]
    buffer = io.BytesIO()
    SimpleDocTemplate(
        buffer,
        pagesize=letter,
        leftMargin=0.6 * inch,
        rightMargin=0.6 * inch,
        topMargin=0.6 * inch,
        bottomMargin=0.6 * inch,
        title=f"{document['title']}: {document['medication_name']}",
    ).build(story)
    return buffer.getvalue()


_FILE_SAFE = re.compile(r"[^a-z0-9]+")


def file_stem(name: str) -> str:
    """A medication name made safe for a download's file name."""

    return _FILE_SAFE.sub("-", name.lower()).strip("-")[:40] or "medication"


def log_line(medication: Medication, request: PriorAuth | None) -> str:
    """One line for the change log."""

    return f"{_value(medication, 'medication_name')} {_value(medication, 'dose')}".strip() + (
        ", urgent" if request is not None and request.urgency == "urgent" else ""
    )

