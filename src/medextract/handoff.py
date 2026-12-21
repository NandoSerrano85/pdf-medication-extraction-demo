"""Split one case into what goes to the insurance and what goes to the pharmacy.

The two recipients need different things. The insurer reviews a claim or a
prior authorization, so it gets the whole request with the evidence: every
medication value, when it was started, the page it was read from, and the
rule findings. The pharmacy fills an order, so it gets who the patient is and
what to dispense, and nothing about the claim.

Each recipient's packet is built from the working copy of the case, so a
reviewer's correction shows up here at once. A medication is only ready for a
recipient when every value that recipient needs has been settled by the
extractor or by a person. Anything else is held back with the reason, never
sent half-checked.

Which fields go where is this demo's reading of the two workflows. It is not
a payer's or a pharmacy's specification, and nothing here transmits anything:
the output is a screen and a CSV download.
"""

from __future__ import annotations

import csv
import io
from typing import Any

from medextract.clinical import evaluate_rules
from medextract.facts import case_facts
from medextract.models import Extraction, FieldName, Medication

_LABELS: dict[str, str] = {
    "medication_name": "Medication",
    "dose": "Dose",
    "frequency": "Frequency",
    "start_date": "Start date",
    "prescriber": "Prescriber",
}

# ``fields`` are sent, in this order. A medication is held back while a
# ``required`` field has no settled value. A field that is sent but not
# required (the insurer's start date) may go out blank once a person has
# looked at it. ``facts`` are the request header lines to include, and
# ``rule_types`` are the kinds of rule finding the recipient acts on.
RECIPIENTS: dict[str, dict[str, Any]] = {
    "insurance": {
        "label": "Insurance",
        "purpose": (
            "For a claim or prior authorization: the full request with the page each "
            "value was read from."
        ),
        "fields": ("medication_name", "dose", "frequency", "start_date", "prescriber"),
        "required": ("medication_name", "dose", "frequency", "prescriber"),
        "cite_page": True,
        "facts": (
            "Patient",
            "Record number",
            "Date of birth",
            "Diagnosis",
            "Requesting provider",
            "Request date",
        ),
        "rule_types": (
            "max_daily_dose",
            "duplicate_class",
            "interaction",
            "step_therapy",
            "complete_order",
            "opioid_daily_total",
            "opioid_with_sedative",
            "opioid_duration",
        ),
        "left_out": (),
    },
    "pharmacy": {
        "label": "Pharmacy",
        "purpose": "For filling the order: who the patient is and what to dispense.",
        "fields": ("medication_name", "dose", "frequency", "prescriber"),
        "required": ("medication_name", "dose", "frequency", "prescriber"),
        "cite_page": False,
        "facts": ("Patient", "Date of birth"),
        "rule_types": (
            "max_daily_dose",
            "duplicate_class",
            "interaction",
            "opioid_daily_total",
            "opioid_with_sedative",
        ),
        "left_out": (
            "Record or claim number",
            "Diagnosis",
            "Request date",
            "Start dates",
            "Page citations",
            "Coverage rules such as step therapy",
        ),
    },
}

NOTE = (
    "Nothing is sent from this screen. Each list is what would go to that recipient, "
    "ready to download or copy. The split is illustrative, not a payer or pharmacy "
    "specification."
)


def build_handoff(
    extraction: Extraction,
    *,
    findings: dict[str, Any] | None = None,
    facts: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Both recipients' packets for one case."""

    findings = findings if findings is not None else evaluate_rules(extraction)
    facts = facts if facts is not None else case_facts(extraction)
    return {
        "case_id": extraction.case_id,
        "note": NOTE,
        "recipients": [
            _packet(key, extraction, findings, facts) for key in RECIPIENTS
        ],
    }


def handoff_csv(extraction: Extraction, recipient: str) -> str:
    """The ready medications for one recipient, one row each."""

    if recipient not in RECIPIENTS:
        raise ValueError("recipient must be insurance or pharmacy")
    spec = RECIPIENTS[recipient]
    packet = _packet(recipient, extraction, {"rules": [], "findings": []}, case_facts(extraction))
    fact_values = {fact["label"]: fact["value"] for fact in packet["facts"]}
    header = ["case_id", *[_column(label) for label in spec["facts"]]]
    header += [_column(_LABELS[name]) for name in spec["fields"]]
    if spec["cite_page"]:
        header.append("source_page")
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(header)
    for item in packet["ready"]:
        row = [extraction.case_id, *[fact_values.get(label, "") for label in spec["facts"]]]
        row += [item["values"].get(name) or "" for name in spec["fields"]]
        if spec["cite_page"]:
            row.append(item["page"] or "")
        writer.writerow([_safe_cell(cell) for cell in row])
    return buffer.getvalue()


def _packet(
    key: str,
    extraction: Extraction,
    findings: dict[str, Any],
    facts: list[dict[str, Any]],
    spec: dict[str, Any] | None = None,
) -> dict[str, Any]:
    # ``spec`` is for a recipient that is not one of the two lists on the
    # hand-off screen, such as the records system in medextract.outbound.
    spec = spec or RECIPIENTS[key]
    ready: list[dict[str, Any]] = []
    held: list[dict[str, Any]] = []
    removed: list[str] = []
    for medication in extraction.medications:
        name = _value(medication, "medication_name")
        if medication.medication_name.human_status == "rejected":
            # A reviewer said this is not a medication on the packet.
            removed.append(_shown(medication, "medication_name") or "Unnamed medication")
            continue
        reasons = _hold_reasons(medication, spec)
        page = medication.source_page or medication.medication_name.page
        if reasons:
            held.append(
                {
                    "medication_id": medication.id,
                    "medication_name": name or "Unnamed medication",
                    "reasons": reasons,
                    "page": page,
                }
            )
            continue
        ready.append(
            {
                "medication_id": medication.id,
                "values": {field: _value(medication, field) for field in spec["fields"]},
                "page": page if spec["cite_page"] else None,
            }
        )
    wanted = {fact["label"]: fact for fact in facts}
    rule_types = {rule["id"]: rule["type"] for rule in findings.get("rules", [])}
    return {
        "id": key,
        "label": spec["label"],
        "purpose": spec["purpose"],
        "fields": [{"key": name, "label": _LABELS[name]} for name in spec["fields"]],
        "cites_page": spec["cite_page"],
        "left_out": list(spec["left_out"]),
        "facts": [wanted[label] for label in spec["facts"] if label in wanted],
        "missing_facts": [label for label in spec["facts"] if label not in wanted],
        "ready": ready,
        "held": held,
        "removed": removed,
        "flags": [
            {
                "id": item["id"],
                "rule_id": item["rule_id"],
                "rule_title": item["rule_title"],
                "severity": item["severity"],
                "message": item["message"],
                "unreviewed": item["unreviewed"],
            }
            for item in findings.get("findings", [])
            if item["status"] == "flag" and rule_types.get(item["rule_id"]) in spec["rule_types"]
        ],
        # Complete means every medication on the case can go to this
        # recipient. An empty packet is not complete.
        "complete": bool(ready) and not held,
    }


def _hold_reasons(medication: Medication, spec: dict[str, Any]) -> list[str]:
    reasons = []
    for field in spec["fields"]:
        cell = medication.field(field)
        label = _LABELS[field]
        if cell.review_required:
            reasons.append(f"{label} is waiting for review")
        elif field in spec["required"] and not _value(medication, field):
            reasons.append(f"{label} is missing")
    return reasons


def _value(medication: Medication, field: FieldName | str) -> str | None:
    cell = medication.field(field)  # type: ignore[arg-type]
    if cell.human_status == "rejected":
        return None
    return cell.normalized or cell.raw


def _shown(medication: Medication, field: FieldName) -> str | None:
    cell = medication.field(field)
    return cell.normalized or cell.raw


def _column(label: str) -> str:
    return label.lower().replace(" ", "_")


def _safe_cell(value: object) -> object:
    """Keep a spreadsheet from running a cell that starts like a formula."""

    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value
