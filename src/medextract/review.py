"""Human review state and an append-only audit log.

The extraction JSON is left untouched. The first edit copies it into the
review directory. Later reads prefer that copy. Reset deletes the copy and
writes an audit event; it does not rewrite history.
"""

from __future__ import annotations

import json
import re
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path

from medextract.fields import build_field
from medextract.models import FIELDS, AuditEvent, Extraction, FieldName, FieldValue
from medextract.paths import lines_from_end, output_dir, review_dir, write_text_atomic

_LOCK = threading.Lock()
_REVIEWER = re.compile(r"[^\w .\-]")


def reviewer_name(value: str | None) -> str:
    if not value:
        return "demo-reviewer"
    cleaned = _REVIEWER.sub("", " ".join(value.split()))[:40].strip()
    return cleaned or "demo-reviewer"


def review_path(case_id: str, root: Path | None = None) -> Path:
    return (root or review_dir()) / f"{case_id}.json"


def audit_path(root: Path | None = None) -> Path:
    return (root or review_dir()) / "audit.jsonl"


def extraction_path(case_id: str, outputs: Path | None = None) -> Path:
    return (outputs or output_dir()) / case_id / "extraction.json"


def load_for_review(
    case_id: str,
    *,
    outputs: Path | None = None,
    reviews: Path | None = None,
) -> tuple[Extraction, bool]:
    """Return the working extraction and whether a newer pipeline output exists."""

    reviewed = review_path(case_id, reviews)
    extracted = extraction_path(case_id, outputs)
    if not extracted.is_file() and not reviewed.is_file():
        raise FileNotFoundError(
            f"No extraction for {case_id}. Run python -m medextract extract --all"
        )
    stale = False
    if reviewed.is_file():
        extraction = Extraction.model_validate_json(reviewed.read_text(encoding="utf-8"))
        if extracted.is_file() and extracted.stat().st_mtime > reviewed.stat().st_mtime + 0.5:
            stale = True
        return extraction, stale
    return Extraction.model_validate_json(extracted.read_text(encoding="utf-8")), False


def apply_decision(
    case_id: str,
    *,
    medication_id: str,
    field: FieldName,
    action: str,
    value: str | None,
    page: int | None,
    reviewer: str,
    outputs: Path | None = None,
    reviews: Path | None = None,
) -> tuple[Extraction, AuditEvent]:
    if action not in {"edit", "approve", "reject", "undo"}:
        raise ValueError("action must be edit, approve, reject, or undo")
    if field not in FIELDS:
        raise ValueError(f"Unknown field {field}")
    with _LOCK:
        extraction, _stale = load_for_review(case_id, outputs=outputs, reviews=reviews)
        updated_meds = []
        event: AuditEvent | None = None
        for medication in extraction.medications:
            if medication.id != medication_id:
                updated_meds.append(medication)
                continue
            current = medication.field(field)
            old_value = current.normalized or current.raw
            if action == "edit":
                cited_page = page if page is not None else current.page
                revised = build_field(
                    field,
                    value,
                    page=cited_page,
                    source_text=current.source_text,
                    page_count=extraction.page_count,
                )
                new_value = revised.normalized or revised.raw
                new_status = "edited"
            elif action == "undo":
                # Put back what the pipeline extracted, flag and all. The
                # audit log keeps the decision that is being undone.
                revised = _machine_field(case_id, medication_id, field, outputs)
                new_value = revised.normalized or revised.raw
                new_status = revised.human_status
            else:
                revised = current
                new_value = old_value
                new_status = "approved" if action == "approve" else "rejected"
            if action != "undo":
                # Any decision means a person has looked at the field, so it
                # stops waiting for review. validation_status keeps the
                # machine's verdict.
                revised = revised.model_copy(
                    update={"human_status": new_status, "review_required": False}
                )
            medication = medication.model_copy(update={field: revised})
            cells = [medication.field(name) for name in FIELDS]
            flagged = any(cell.validation_status == "needs_review" for cell in cells)
            medication = medication.model_copy(
                update={
                    "review_required": any(cell.review_required for cell in cells),
                    "validation_status": "needs_review" if flagged else "accepted",
                }
            )
            updated_meds.append(medication)
            event = AuditEvent(
                id=str(uuid.uuid4()),
                ts=_now(),
                reviewer=reviewer_name(reviewer),
                case_id=case_id,
                medication_id=medication_id,
                field=field,
                action=action,  # type: ignore[arg-type]
                old_value=old_value,
                new_value=new_value,
                old_human_status=current.human_status,
                new_human_status=new_status,
            )
        if event is None:
            raise KeyError(f"No medication {medication_id} on {case_id}")
        extraction = extraction.model_copy(update={"medications": updated_meds})
        _save_review(extraction, reviews)
        _append_audit(event, reviews)
        return extraction, event


def reset_review(
    case_id: str,
    *,
    reviewer: str,
    outputs: Path | None = None,
    reviews: Path | None = None,
) -> Extraction:
    with _LOCK:
        path = review_path(case_id, reviews)
        if path.is_file():
            path.unlink()
        event = AuditEvent(
            id=str(uuid.uuid4()),
            ts=_now(),
            reviewer=reviewer_name(reviewer),
            case_id=case_id,
            medication_id=None,
            field=None,
            action="reset",
            old_value=None,
            new_value=None,
            old_human_status=None,
            new_human_status=None,
        )
        _append_audit(event, reviews)
        extraction, _stale = load_for_review(case_id, outputs=outputs, reviews=reviews)
        return extraction


ROUTES = {
    "clinical_review": "Sent to clinical review",
    "ready": "Evidence ready for the adjuster's decision",
}


def route_path(case_id: str, root: Path | None = None) -> Path:
    return (root or review_dir()) / f"{case_id}.route.json"


def read_route(case_id: str, *, reviews: Path | None = None) -> dict:
    path = route_path(case_id, reviews)
    if not path.is_file():
        return {"status": "new", "label": "Not routed yet", "note": "", "by": None, "ts": None}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        data = {}
    status = data.get("status") if data.get("status") in ROUTES else "new"
    return {
        "status": status,
        "label": ROUTES.get(status, "Not routed yet"),
        "note": str(data.get("note") or ""),
        "by": data.get("by"),
        "ts": data.get("ts"),
    }


def route_case(
    case_id: str,
    *,
    status: str,
    note: str,
    reviewer: str,
    outputs: Path | None = None,
    reviews: Path | None = None,
) -> dict:
    """Record where the adjuster sent the case. This is routing, not a decision."""

    if status not in ROUTES:
        raise ValueError("status must be clinical_review or ready")
    with _LOCK:
        load_for_review(case_id, outputs=outputs, reviews=reviews)
        previous = read_route(case_id, reviews=reviews)
        record = {
            "status": status,
            "note": " ".join(note.split())[:500],
            "by": reviewer_name(reviewer),
            "ts": _now(),
        }
        write_text_atomic(route_path(case_id, reviews), json.dumps(record, indent=2) + "\n")
        event = AuditEvent(
            id=str(uuid.uuid4()),
            ts=record["ts"],
            reviewer=record["by"],
            case_id=case_id,
            medication_id=None,
            field=None,
            action="route",
            old_value=previous["status"],
            new_value=f"{status}: {record['note']}" if record["note"] else status,
        )
        _append_audit(event, reviews)
    return read_route(case_id, reviews=reviews)


def read_audit(
    case_id: str | None = None,
    *,
    reviews: Path | None = None,
    limit: int = 50,
) -> list[AuditEvent]:
    path = audit_path(reviews)
    if not path.is_file():
        return []
    # Newest first, stopping once there are enough. The quick text test skips
    # other cases' lines before the slower full parse.
    marker = None if case_id is None else json.dumps(case_id)
    events: list[AuditEvent] = []
    for line in lines_from_end(path):
        if len(events) >= limit:
            break
        if not line.strip() or (marker is not None and marker not in line):
            continue
        try:
            event = AuditEvent.model_validate_json(line)
        except ValueError:
            # A line still being appended, or cut off by a crash. Skip it so
            # one bad line cannot make every case unreadable.
            continue
        if case_id is None or event.case_id == case_id:
            events.append(event)
    events.reverse()
    return events


def _machine_field(
    case_id: str, medication_id: str, field: FieldName, outputs: Path | None
) -> FieldValue:
    path = extraction_path(case_id, outputs)
    if not path.is_file():
        raise ValueError("The original extraction is missing, so there is nothing to undo to")
    original = Extraction.model_validate_json(path.read_text(encoding="utf-8"))
    for medication in original.medications:
        if medication.id == medication_id:
            return medication.field(field)
    raise ValueError("This medication is not in the original extraction")


def _save_review(extraction: Extraction, reviews: Path | None) -> None:
    path = review_path(extraction.case_id, reviews)
    write_text_atomic(path, json.dumps(extraction.model_dump(mode="json"), indent=2) + "\n")


def _append_audit(event: AuditEvent, reviews: Path | None) -> None:
    folder = reviews or review_dir()
    folder.mkdir(parents=True, exist_ok=True)
    with audit_path(reviews).open("a", encoding="utf-8") as handle:
        handle.write(event.model_dump_json() + "\n")


def _now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()
