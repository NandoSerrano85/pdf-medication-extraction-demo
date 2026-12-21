"""The review record: what the software read, what people changed, and where.

One document per case that can be handed to someone who was not in the
room: every value with the page it was read from, the value the software
first read beside the final one, who confirmed, corrected or marked it
wrong and when, what was still open at the time, and the full decision log
including decisions that were later undone.

It is built from three things that already exist and are never rewritten:
the machine extraction, the reviewer's working copy, and the append-only
audit log. Two fingerprints let a reader check that nothing was altered
afterwards: one of the machine extraction file, one of the record itself.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from medextract.clinical import evaluate_rules
from medextract.history import build_history, with_settled_checks
from medextract.models import FIELDS, AuditEvent, Extraction
from medextract.nameguard import name_guard
from medextract.opioids import opioid_checks, opioid_view, with_settled_opioids
from medextract.packet import check_packet, packet_checks
from medextract.paths import read_bytes, read_text
from medextract.patientname import read_patient
from medextract.physician import open_warnings, prescriptions, sign_off_state
from medextract.review import (
    extraction_path,
    load_for_review,
    read_audit,
    read_route,
    settled_from,
)
from medextract.signing import (
    STATUS_TEXT,
    VALID,
    check_events,
    signature_code,
    signing_key,
    summarize,
)

NOTE = (
    "This record shows what the software read from a synthetic document and what "
    "people changed. It is a record of review, not a clinical opinion or a decision."
)
FIELD_LABELS = {
    "medication_name": "Medication",
    "dose": "Dose",
    "frequency": "How often",
    "start_date": "Start date",
    "prescriber": "Prescriber",
}
# How a value stands at the time of export, in the words the record uses.
STANDING = {
    "approved": "Confirmed by a person",
    "edited": "Corrected by a person",
    "rejected": "Marked wrong by a person",
    "flagged": "Flagged, not yet reviewed",
    "as_read": "As read, not flagged",
    "empty": "Nothing read",
}
_ACTIONS = {
    "approve": "confirmed",
    "edit": "corrected",
    "reject": "marked wrong",
    "undo": "undid a decision on",
    "reset": "started the review over",
    "route": "routed the case",
    "confirm_check": "checked an item against its page",
    "reopen_check": "reopened a check",
    "clear_warning": "cleared a warning, as the doctor",
    "restore_warning": "put a cleared warning back",
    "sign_off": "signed off the medication list",
    "withdraw_sign_off": "withdrew the sign-off",
    "confirm_prescription": "confirmed writing the order for",
    "dispute_prescription": "disputed the order for",
    "reopen_prescription": "took back the answer on the order for",
    "confirm_patient": "confirmed the patient's name",
    "correct_patient": "corrected the patient's name",
    "undo_patient": "took back the choice of the patient's name",
    "merge_patient": "merged two patient records",
    "split_patient": "moved the packet to a patient record of its own",
    "place_patient": "put the packet in a patient record",
    "apart_patient": "noted two patient records as different people",
    "undo_patient_link": "undid a change to the patient record",
    "send": "sent to another system",
    "send_failed": "tried to send to another system, and it was not sent",
    "add_order": "wrote a new order in the app:",
    "cancel_order": "removed an order written in the app:",
    "prepare_prior_auth": "prepared a prior authorization request for",
    "withdraw_prior_auth": "took back the prior authorization request for",
}
_EVERYTHING = 100_000


def build_record(
    case_id: str,
    *,
    title: str = "",
    exported_by: str = "",
    outputs: Path | None = None,
    reviews: Path | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    extraction, stale = load_for_review(case_id, outputs=outputs, reviews=reviews)
    machine_path = extraction_path(case_id, outputs)
    machine = (
        Extraction.model_validate_json(read_text(machine_path))
        if machine_path.is_file()
        else None
    )
    events = read_audit(case_id, reviews=reviews, limit=_EVERYTHING)
    statuses = check_events(events, key=signing_key(reviews))
    values = _values(extraction, machine, events)
    settled = settled_from(events)
    history = with_settled_checks(build_history(extraction, machine), settled)
    opioids = with_settled_opioids(opioid_view(extraction, history), settled)
    counts = {key: sum(1 for row in values if row["standing"] == key) for key in STANDING}
    record: dict[str, Any] = {
        "note": NOTE,
        "case_id": case_id,
        "title": title or case_id,
        "source_file": extraction.source_file,
        "page_count": extraction.page_count,
        "read_at": extraction.extracted_at,
        "read_by": f"{extraction.mode} ({extraction.model})",
        "exported_at": (now or datetime.now(UTC)).replace(microsecond=0).isoformat(),
        "exported_by": exported_by,
        # True when the document was read again after the review began, so the
        # review may rest on an older reading.
        "read_again_since_review": stale,
        "machine_fingerprint": _file_sha256(machine_path),
        "summary": {
            "medications": len(extraction.medications),
            "values": len(values) - counts["empty"],
            **counts,
            "people": sorted({event.reviewer for event in events}),
            "decisions": len(events),
        },
        # The patient's name in use, and whether a person chose it.
        "patient": (patient := _patient(extraction)),
        "values": values,
        "open_items": [
            *patient.pop("open"),
            *_open_items(extraction, machine, settled),
            *_disputed(extraction, events),
        ],
        # The doctor's final approval, if one stands on the list as it is.
        "sign_off": sign_off_state(
            events, extraction, open_warnings=open_warnings(history, opioids)
        ),
        "route": read_route(case_id, reviews=reviews),
        "log": [
            _log_line(event, extraction, status)
            for event, status in zip(events, statuses, strict=True)
        ],
        # Every entry of the log is signed. This counts how many signatures
        # checked out when the record was made.
        "signatures": summarize(statuses),
    }
    record["record_fingerprint"] = fingerprint(record)
    return record


def _patient(extraction: Extraction) -> dict[str, Any]:
    reading = read_patient(extraction)
    read = reading["name"]
    decision = extraction.patient_decision
    if decision is not None:
        return {
            "name": decision.name,
            "read": decision.read,
            "standing": f"{decision.action.capitalize()} by a person",
            "by": decision.by_name or decision.by,
            "at": decision.at,
            "open": [],
        }
    found: dict[str, Any] = {
        "name": read["value"] if read else None,
        "read": read["value"] if read else None,
        "standing": "Not named in the packet" if not read else "As read",
        "by": None,
        "at": None,
        "open": [],
    }
    if read and reading["reasons"]:
        found["standing"] = "As read, not yet checked by a person"
        found["open"] = [
            {
                "kind": "Patient name",
                "text": f"{read['value']}: " + " ".join(reading["reasons"]),
                "pages": [read["page"]],
            }
        ]
    return found


def fingerprint(record: dict[str, Any]) -> str:
    """SHA-256 of the record's content, leaving out the fingerprint itself."""

    body = {key: value for key, value in record.items() if key != "record_fingerprint"}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _file_sha256(path: Path) -> str | None:
    if not path.is_file():
        return None
    return hashlib.sha256(read_bytes(path)).hexdigest()


def _values(
    extraction: Extraction, machine: Extraction | None, events: list[AuditEvent]
) -> list[dict[str, Any]]:
    first_read = {med.id: med for med in (machine.medications if machine else [])}
    # Decisions before the last "start over" no longer stand. They stay in the log.
    last_reset = max(
        (index for index, event in enumerate(events) if event.action == "reset"), default=-1
    )
    standing = events[last_reset + 1 :]
    rows = []
    for medication in extraction.medications:
        name_cell = medication.medication_name
        for field in FIELDS:
            cell = medication.field(field)
            first = first_read.get(medication.id)
            original = first.field(field) if first else None
            read_value = (original.normalized or original.raw) if original else None
            value = cell.normalized or cell.raw
            decision = next(
                (
                    event
                    for event in reversed(standing)
                    if event.medication_id == medication.id
                    and event.field == field
                    and event.action != "undo"
                    and event.new_human_status == cell.human_status
                ),
                None,
            )
            if cell.human_status in {"approved", "edited", "rejected"}:
                state = cell.human_status
            elif cell.review_required:
                state = "flagged"
            elif value:
                state = "as_read"
            else:
                state = "empty"
            rows.append(
                {
                    "medication_id": medication.id,
                    "medication": name_cell.normalized or name_cell.raw or medication.id,
                    "field": field,
                    "field_label": FIELD_LABELS[field],
                    "read_value": read_value,
                    "final_value": value,
                    "standing": state,
                    "standing_label": STANDING[state],
                    "by": decision.reviewer if decision else None,
                    "at": decision.ts if decision else None,
                    "page": cell.page,
                    "source_text": cell.source_text,
                    "flag_reasons": list(cell.reasons),
                }
            )
    return rows


def _open_items(
    extraction: Extraction,
    machine: Extraction | None,
    settled: dict[str, dict[str, str]],
) -> list[dict[str, Any]]:
    """What still needed a person when the record was made."""

    items: list[dict[str, Any]] = []
    for finding in evaluate_rules(extraction)["findings"]:
        if finding["status"] == "flag":
            items.append(
                {
                    "kind": "Medication rule",
                    "text": f"{finding['rule_id']}: {finding['message']}",
                    "pages": sorted(
                        {item["page"] for item in finding.get("evidence", []) if item.get("page")}
                    ),
                }
            )
    for drug in with_settled_checks(build_history(extraction, machine), settled)["drugs"]:
        for check in drug["checks"]:
            if not check["settled"]:
                items.append(
                    {
                        "kind": "Medication history",
                        "text": f"{drug['name']}: {check['text']}",
                        "pages": [check["page"]] if check["page"] else [],
                    }
                )
    for check in name_guard(extraction)["checks"]:
        if check["level"] == "warn" and not check["settled"]:
            items.append(
                {"kind": "Drug name check", "text": check["message"], "pages": [check["page"]]}
            )
    history = build_history(extraction, machine)
    for item in packet_checks(check_packet(extraction)):
        if item["key"] not in settled:
            items.append({"kind": "Packet check", "text": item["text"], "pages": [item["page"]]})
    # The total, a sedative beside an opioid and long use are medication rules
    # and are listed above. An order left out of the total is not.
    for item in opioid_checks(opioid_view(extraction, history)):
        if item["part"] == "uncounted" and item["key"] not in settled:
            items.append(
                {
                    "kind": "Opioid and sedative safety",
                    "text": item["text"],
                    "pages": [item["page"]] if item["page"] else [],
                }
            )
    return items


def _disputed(extraction: Extraction, events: list[AuditEvent]) -> list[dict[str, Any]]:
    """Orders the named prescriber says are not theirs or not right."""

    by_id = {item.id: item for item in extraction.medications}
    items = []
    for row in prescriptions(extraction, events):
        if row["standing"] != "disputed":
            continue
        medication = by_id[row["medication_id"]]
        name = medication.medication_name.normalized or medication.medication_name.raw or "?"
        page = medication.prescriber.page or medication.source_page
        items.append(
            {
                "kind": "Prescriber's answer",
                "text": f"{row['name']} disputes the order for {name}: {row['note']}",
                "pages": [page] if page else [],
            }
        )
    return items


def _log_line(event: AuditEvent, extraction: Extraction, status: str) -> dict[str, Any]:
    names = {
        med.id: med.medication_name.normalized or med.medication_name.raw or med.id
        for med in extraction.medications
    }
    return {
        "at": event.ts,
        "by": event.reviewer,
        "by_name": event.signer_name,
        "role": event.signer_role,
        "signature": signature_code(event.signature),
        "signature_status": status,
        "signature_note": STATUS_TEXT[status],
        "action": event.action,
        "action_label": _ACTIONS.get(event.action, event.action),
        "medication": names.get(event.medication_id or "", event.medication_id),
        "field": event.field,
        "field_label": FIELD_LABELS.get(event.field or "", event.field),
        "from": event.old_value,
        "to": event.new_value,
        "note": event.note,
    }


ROLE_LABELS = {
    "clinician": "clinical reviewer",
    "adjuster": "adjuster",
    "admin": "admin",
    "doctor": "doctor",
}


def _signature_line(counts: dict[str, Any]) -> str:
    """One sentence on how the signatures stood when the record was made."""

    parts = [
        f"{counts['valid']} of {counts['entries']} entries carry a signature that checks out."
    ]
    if counts["problems"]:
        parts.append(
            f"{counts['problems']} did not check out: the log was altered after it was written."
        )
    if counts["unchecked"]:
        parts.append(f"{counts['unchecked']} were signed with a different key.")
    if counts["unsigned"]:
        parts.append(f"{counts['unsigned']} were recorded before signatures were added.")
    return " ".join(parts)


def record_csv(record: dict[str, Any]) -> str:
    """One row per value: what was read, what stands, who decided, and the page."""

    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(
        ["Medication", "Value", "Read by the software", "Final", "Standing", "By", "When",
         "Page", "Source text"]
    )
    for row in record["values"]:
        if row["standing"] == "empty":
            continue
        writer.writerow(
            [
                _safe(row["medication"]),
                row["field_label"],
                _safe(row["read_value"]),
                _safe(row["final_value"]),
                row["standing_label"],
                _safe(row["by"]),
                row["at"] or "",
                row["page"] or "",
                _safe(row["source_text"]),
            ]
        )
    return out.getvalue()


def _safe(value: str | None) -> str:
    """Keep a spreadsheet from running a cell that starts like a formula."""

    text = value or ""
    return f"'{text}" if text[:1] in {"=", "+", "-", "@", "\t", "\r"} else text


def _when(stamp: str | None) -> str:
    """"2026-12-16T05:48:16+00:00" as "2026-12-16 05:48 UTC"."""

    if not stamp:
        return ""
    try:
        moment = datetime.fromisoformat(stamp).astimezone(UTC)
    except ValueError:
        return stamp
    return moment.strftime("%Y-%m-%d %H:%M UTC")


def _patient_line(patient: dict[str, Any]) -> str:
    if not patient.get("name"):
        return "Patient: not named in the packet."
    line = f"Patient: {patient['name']}. {patient['standing']}"
    if patient.get("by"):
        line += f" ({patient['by']}, {_when(patient['at'])})"
        if patient.get("read") and patient["read"] != patient["name"]:
            line += f". The software had read {patient['read']}"
    return line + "."


def _sign_off_line(state: dict[str, Any]) -> str:
    """The doctor's sign-off in one sentence, for the top of the record."""

    if state["signed"]:
        left = (
            f" {state['open_warnings']} warning(s) were not cleared."
            if state["open_warnings"]
            else ""
        )
        return f"Signed off by {state['name']} ({state['by']}), {_when(state['at'])}.{left}"
    if state["stale"]:
        return (
            f"Signed off by {state['name']} on {_when(state['at'])}, but "
            f"{state['changes_since']} decision(s) were made afterwards. "
            "The list as it stands is not signed off."
        )
    return "No doctor has signed off this medication list."


def record_pdf(record: dict[str, Any]) -> bytes:
    """The record as a printable document."""

    from xml.sax.saxutils import escape

    from reportlab.lib import colors
    from reportlab.lib.pagesizes import landscape, letter
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import inch
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    styles = getSampleStyleSheet()
    body = ParagraphStyle("body", parent=styles["BodyText"], fontSize=8.5, leading=11)
    small = ParagraphStyle("small", parent=body, fontSize=7.5, leading=9.5, textColor=colors.grey)
    head = ParagraphStyle("head", parent=styles["Heading2"], fontSize=12, spaceBefore=10)

    def cell(text: Any, style=body) -> Paragraph:
        return Paragraph(escape(str(text if text not in (None, "") else "-")), style)

    def table(rows: list[list[Any]], widths: list[float]) -> Table:
        made = Table(rows, colWidths=[width * inch for width in widths], repeatRows=1)
        made.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f3e7df")),
                    ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#c9b8ad")),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 4),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ]
            )
        )
        return made

    summary = record["summary"]
    people = ", ".join(summary["people"]) or "nobody yet"
    story: list[Any] = [
        Paragraph("SYNTHETIC RECORD, NOT A REAL PATIENT", small),
        Paragraph(f"Review record: {escape(record['title'])}", styles["Title"]),
        cell(record["note"], small),
        Spacer(1, 6),
        cell(
            f"Source file {record['source_file']}, {record['page_count']} pages. Read "
            f"{_when(record['read_at'])} by {record['read_by']}. Record made "
            f"{_when(record['exported_at'])}"
            + (f" by {record['exported_by']}." if record["exported_by"] else ".")
        ),
        cell(
            f"{summary['medications']} medications, {summary['values']} values. "
            f"{summary['approved']} confirmed, {summary['edited']} corrected, "
            f"{summary['rejected']} marked wrong, {summary['flagged']} flagged and not yet "
            f"reviewed, {summary['as_read']} as read with no flag. "
            f"{summary['decisions']} decisions by {people}."
        ),
    ]
    story.append(cell(_patient_line(record.get("patient") or {})))
    story.append(cell(_sign_off_line(record["sign_off"])))
    if record["read_again_since_review"]:
        story.append(
            cell("The document was read again after this review began. Check the review.")
        )

    story.append(Paragraph("What still needed a person", head))
    if record["open_items"]:
        rows = [[cell("Kind"), cell("What"), cell("Pages")]]
        for item in record["open_items"]:
            pages = ", ".join(str(page) for page in item["pages"])
            rows.append([cell(item["kind"]), cell(item["text"]), cell(pages)])
        story.append(table(rows, [1.4, 7.6, 1.0]))
    else:
        story.append(cell("Nothing was open when this record was made."))

    story.append(Paragraph("Every value", head))
    rows = [
        [cell(label) for label in
         ("Medication", "Value", "Read by the software", "Final", "Standing", "By and when",
          "Page", "Source text")]
    ]
    for row in record["values"]:
        if row["standing"] == "empty":
            continue
        who = f"{row['by']}, {_when(row['at'])}" if row["by"] else ""
        rows.append(
            [
                cell(row["medication"]),
                cell(row["field_label"]),
                cell(row["read_value"]),
                cell(row["final_value"]),
                cell(row["standing_label"]),
                cell(who, small),
                cell(row["page"]),
                cell(row["source_text"], small),
            ]
        )
    story.append(table(rows, [1.1, 0.8, 1.2, 1.2, 1.2, 1.3, 0.4, 2.8]))

    story.append(Paragraph("Signed change log, oldest first", head))
    if record["log"]:
        story.append(cell(_signature_line(record["signatures"]), small))
        rows = [
            [cell(label) for label in ("When", "Signed by", "What", "From", "To", "Signature")]
        ]
        for line in record["log"]:
            what = line["action_label"]
            if line["medication"]:
                what += f" {line['field_label'] or ''} of {line['medication']}"
            who = line["by_name"] or line["by"]
            if line["role"]:
                who += f" ({ROLE_LABELS.get(line['role'], line['role'])})"
            if line["by_name"] and line["by_name"] != line["by"]:
                who += f", account {line['by']}"
            mark = line["signature"] or "not signed"
            if line["signature"] and line["signature_status"] != VALID:
                mark += f". {line['signature_note']}"
            rows.append(
                [cell(_when(line["at"]), small), cell(who), cell(what), cell(line["from"]),
                 cell(" ".join(part for part in (line["to"], line.get("note")) if part)),
                 cell(mark, small)]
            )
        story.append(table(rows, [1.4, 1.7, 2.6, 1.5, 1.5, 1.3]))
    else:
        story.append(cell("No one has made a decision on this case yet."))

    story += [
        Spacer(1, 10),
        cell(f"Fingerprint of the software's reading: {record['machine_fingerprint']}", small),
        cell(f"Fingerprint of this record: {record['record_fingerprint']}", small),
    ]
    buffer = io.BytesIO()
    SimpleDocTemplate(
        buffer,
        pagesize=landscape(letter),
        leftMargin=0.5 * inch,
        rightMargin=0.5 * inch,
        topMargin=0.5 * inch,
        bottomMargin=0.5 * inch,
        title=f"Review record: {record['title']}",
    ).build(story)
    return buffer.getvalue()
