"""Human review state and an append-only audit log.

The extraction JSON is left untouched. The first edit makes a working copy.
Later reads prefer that copy. Reset deletes the copy and writes an audit
event; it does not rewrite history.

The copy, the routing note and the log live in the review folder for the
local demo, and in the encrypted database when one is configured. See
``medextract.store``.
"""

from __future__ import annotations

import json
import re
import threading
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from medextract.fields import build_field
from medextract.models import (
    FIELDS,
    AuditEvent,
    Extraction,
    FieldName,
    FieldValue,
    Medication,
    PatientDecision,
    PriorAuth,
    WrittenOrder,
)
from medextract.orders import order_line
from medextract.paths import output_dir, read_text, review_dir
from medextract.patientname import clean_typed_name, name_key, read_patient
from medextract.signing import (
    STATUS_TEXT,
    Signer,
    check_events,
    sign_event,
    signature_code,
    signing_key,
    summarize,
)
from medextract.store import store_for

# A typed dose that is only a number ("25", "2.5", "1/2") has lost its unit.
_BARE_NUMBER = re.compile(r"\s*\d[\d\s.,/]*")

_LOCK = threading.Lock()


@contextmanager
def _saving(reviews: Path | None):
    """Hold both locks for a read followed by a write.

    The thread lock orders the threads of this process. The store's lock
    orders every server process on the same review data, so two reviewers
    served by different workers cannot overwrite each other's save.
    """

    with _LOCK, store_for(reviews).exclusive("review"):
        yield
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

    reviewed = store_for(reviews).read(case_id, "review")
    extracted = extraction_path(case_id, outputs)
    if not extracted.is_file() and reviewed is None:
        raise FileNotFoundError(
            f"No extraction for {case_id}. Run python -m medextract extract --all"
        )
    stale = False
    if reviewed is not None:
        text, saved_at = reviewed
        extraction = Extraction.model_validate_json(text)
        if extracted.is_file() and extracted.stat().st_mtime > saved_at + 0.5:
            stale = True
        return extraction, stale
    return Extraction.model_validate_json(read_text(extracted)), False


def apply_decision(
    case_id: str,
    *,
    medication_id: str,
    field: FieldName,
    action: str,
    value: str | None,
    page: int | None,
    reviewer: str,
    signer: Signer | None = None,
    outputs: Path | None = None,
    reviews: Path | None = None,
) -> tuple[Extraction, AuditEvent]:
    if action not in {"edit", "approve", "reject", "undo"}:
        raise ValueError("action must be edit, approve, reject, or undo")
    if field not in FIELDS:
        raise ValueError(f"Unknown field {field}")
    with _saving(reviews):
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
                if field == "dose" and _BARE_NUMBER.fullmatch(value or ""):
                    raise ValueError("A dose needs its unit, for example 25 mg.")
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
            elif action == "undo" and any(
                item.medication_id == medication_id for item in extraction.written_orders
            ):
                raise ValueError(
                    "This order was written in the app, so there is no reading to go back to."
                )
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
        event = _append_audit(event, reviews, signer)
        return extraction, event


def decide_patient(
    case_id: str,
    *,
    action: str,
    name: str | None,
    reviewer: str,
    signer: Signer | None = None,
    outputs: Path | None = None,
    reviews: Path | None = None,
) -> tuple[Extraction, AuditEvent]:
    """Record the patient name a person chose for this packet, or take that
    choice back.

    ``set`` with the name as it was read confirms it. Any other name corrects
    it. ``undo`` returns to the name as read. The choice is kept on the review
    copy, so everything that shows the patient uses it, and the log keeps who
    chose what.
    """

    if action not in {"set", "undo"}:
        raise ValueError("action must be set or undo")
    with _saving(reviews):
        extraction, _stale = load_for_review(case_id, outputs=outputs, reviews=reviews)
        previous = extraction.patient_decision
        read = read_patient(extraction)["name"]
        read_value = read["value"] if read else None
        shown = previous.name if previous is not None else read_value
        if action == "undo":
            if previous is None:
                raise ValueError("Nobody has chosen a name for this packet yet.")
            decision, audit_action, new_value = None, "undo_patient", read_value
        else:
            chosen = clean_typed_name(name)
            confirmed = name_key(chosen) == name_key(read_value)
            if confirmed and read_value:
                # Keep the packet's own spelling and capitals.
                chosen = read_value
            reviewer_id = reviewer_name(reviewer)
            decision = PatientDecision(
                name=chosen,
                read=read_value,
                action="confirmed" if confirmed else "corrected",
                by=reviewer_id,
                by_name=signer.name if signer else None,
                at=_now(),
            )
            audit_action = "confirm_patient" if confirmed else "correct_patient"
            new_value = chosen
        extraction = extraction.model_copy(update={"patient_decision": decision})
        _save_review(extraction, reviews)
        event = AuditEvent(
            id=str(uuid.uuid4()),
            ts=decision.at if decision else _now(),
            reviewer=reviewer_name(reviewer),
            case_id=case_id,
            medication_id=None,
            field="patient_name",
            action=audit_action,  # type: ignore[arg-type]
            old_value=shown,
            new_value=new_value,
        )
        event = _append_audit(event, reviews, signer)
        return extraction, event


def reset_review(
    case_id: str,
    *,
    reviewer: str,
    signer: Signer | None = None,
    outputs: Path | None = None,
    reviews: Path | None = None,
) -> Extraction:
    with _saving(reviews):
        kept = _written_work(case_id, outputs, reviews)
        store_for(reviews).delete(case_id, "review")
        if kept is not None:
            # Starting over erases decisions on what was read. An order a
            # doctor wrote and a prepared request are not readings, so they
            # stay. A request shows as out of date if its order's values
            # went back to something else.
            fresh, _stale = load_for_review(case_id, outputs=outputs, reviews=reviews)
            _save_review(
                fresh.model_copy(
                    update={
                        "medications": [*fresh.medications, *kept[0]],
                        "written_orders": kept[1],
                        "prior_auths": kept[2],
                    }
                ),
                reviews,
            )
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
        _append_audit(event, reviews, signer)
        extraction, _stale = load_for_review(case_id, outputs=outputs, reviews=reviews)
        return extraction


def _written_work(
    case_id: str, outputs: Path | None, reviews: Path | None
) -> tuple[list[Medication], list[WrittenOrder], list[PriorAuth]] | None:
    """The written orders and prepared requests on the review copy, if any."""

    if store_for(reviews).read(case_id, "review") is None:
        return None
    current, _stale = load_for_review(case_id, outputs=outputs, reviews=reviews)
    if not current.written_orders and not current.prior_auths:
        return None
    written = {item.medication_id for item in current.written_orders}
    return (
        [medication for medication in current.medications if medication.id in written],
        current.written_orders,
        current.prior_auths,
    )


def add_order(
    case_id: str,
    *,
    order: Medication,
    reviewer: str,
    signer: Signer | None = None,
    note: str | None = None,
    outputs: Path | None = None,
    reviews: Path | None = None,
) -> tuple[Extraction, AuditEvent]:
    """Put an order a doctor wrote on the packet's medication list."""

    with _saving(reviews):
        extraction, _stale = load_for_review(case_id, outputs=outputs, reviews=reviews)
        stamp = _now()
        mark = WrittenOrder(
            medication_id=order.id,
            by=reviewer_name(reviewer),
            by_name=signer.name if signer else None,
            at=stamp,
        )
        extraction = extraction.model_copy(
            update={
                "medications": [*extraction.medications, order],
                "written_orders": [*extraction.written_orders, mark],
            }
        )
        _save_review(extraction, reviews)
        event = AuditEvent(
            id=str(uuid.uuid4()),
            ts=stamp,
            reviewer=reviewer_name(reviewer),
            case_id=case_id,
            medication_id=order.id,
            field=None,
            action="add_order",
            new_value=order_line(order)[:500],
            note=" ".join(note.split())[:500] if note else None,
        )
        return extraction, _append_audit(event, reviews, signer)


def cancel_order(
    case_id: str,
    *,
    medication_id: str,
    reviewer: str,
    signer: Signer | None = None,
    note: str | None = None,
    outputs: Path | None = None,
    reviews: Path | None = None,
) -> tuple[Extraction, AuditEvent]:
    """Take an order written in the app off the packet. A medication that was
    read from a page cannot be removed this way. The log keeps the order."""

    with _saving(reviews):
        extraction, _stale = load_for_review(case_id, outputs=outputs, reviews=reviews)
        if medication_id not in {item.medication_id for item in extraction.written_orders}:
            raise KeyError(f"No order written in the app with id {medication_id}")
        order = next(item for item in extraction.medications if item.id == medication_id)
        extraction = extraction.model_copy(
            update={
                "medications": [m for m in extraction.medications if m.id != medication_id],
                "written_orders": [
                    item
                    for item in extraction.written_orders
                    if item.medication_id != medication_id
                ],
                # A request for an order that no longer exists goes with it.
                "prior_auths": [
                    item for item in extraction.prior_auths if item.medication_id != medication_id
                ],
            }
        )
        _save_review(extraction, reviews)
        event = AuditEvent(
            id=str(uuid.uuid4()),
            ts=_now(),
            reviewer=reviewer_name(reviewer),
            case_id=case_id,
            medication_id=medication_id,
            field=None,
            action="cancel_order",
            old_value=order_line(order)[:500],
            note=" ".join(note.split())[:500] if note else None,
        )
        return extraction, _append_audit(event, reviews, signer)


def set_prior_auth(
    case_id: str,
    *,
    medication_id: str,
    request: PriorAuth | None,
    text: str,
    reviewer: str,
    signer: Signer | None = None,
    outputs: Path | None = None,
    reviews: Path | None = None,
) -> tuple[Extraction, AuditEvent]:
    """Keep a prepared prior authorization request for one medication, or
    with ``request`` None take it back. ``text`` is the log's one line."""

    with _saving(reviews):
        extraction, _stale = load_for_review(case_id, outputs=outputs, reviews=reviews)
        if all(item.id != medication_id for item in extraction.medications):
            raise KeyError(f"No medication {medication_id} on {case_id}")
        others = [item for item in extraction.prior_auths if item.medication_id != medication_id]
        if request is None and len(others) == len(extraction.prior_auths):
            raise ValueError("There is no request to take back.")
        extraction = extraction.model_copy(
            update={"prior_auths": others if request is None else [*others, request]}
        )
        _save_review(extraction, reviews)
        event = AuditEvent(
            id=str(uuid.uuid4()),
            ts=request.at if request else _now(),
            reviewer=reviewer_name(reviewer),
            case_id=case_id,
            medication_id=medication_id,
            field=None,
            action="prepare_prior_auth" if request else "withdraw_prior_auth",
            new_value=text[:500],
            note=request.reason[:500] if request else None,
        )
        return extraction, _append_audit(event, reviews, signer)


ROUTES = {
    "clinical_review": "Sent to clinical review",
    "ready": "Evidence ready for the adjuster's decision",
}


def route_path(case_id: str, root: Path | None = None) -> Path:
    return (root or review_dir()) / f"{case_id}.route.json"


def read_route(case_id: str, *, reviews: Path | None = None) -> dict:
    stored = store_for(reviews).read(case_id, "route")
    if stored is None:
        return {"status": "new", "label": "Not routed yet", "note": "", "by": None, "ts": None}
    try:
        data = json.loads(stored[0])
    except ValueError:
        data = {}
    if not isinstance(data, dict):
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
    signer: Signer | None = None,
    outputs: Path | None = None,
    reviews: Path | None = None,
) -> dict:
    """Record where the adjuster sent the case. This is routing, not a decision."""

    if status not in ROUTES:
        raise ValueError("status must be clinical_review or ready")
    with _saving(reviews):
        load_for_review(case_id, outputs=outputs, reviews=reviews)
        previous = read_route(case_id, reviews=reviews)
        record = {
            "status": status,
            "note": " ".join(note.split())[:500],
            "by": reviewer_name(reviewer),
            "ts": _now(),
        }
        store_for(reviews).write(case_id, "route", json.dumps(record, indent=2) + "\n")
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
        _append_audit(event, reviews, signer)
    return read_route(case_id, reviews=reviews)


def settle_history_check(
    case_id: str,
    *,
    key: str,
    text: str,
    action: str,
    reviewer: str,
    signer: Signer | None = None,
    outputs: Path | None = None,
    reviews: Path | None = None,
) -> AuditEvent:
    """Record that a person checked one check against the page, or took that
    back. The check may come from the medication history, the packet check
    or the opioid view. Only the log changes. No value is touched."""

    if action not in {"confirm", "reopen"}:
        raise ValueError("action must be confirm or reopen")
    with _saving(reviews):
        load_for_review(case_id, outputs=outputs, reviews=reviews)
        event = AuditEvent(
            id=str(uuid.uuid4()),
            ts=_now(),
            reviewer=reviewer_name(reviewer),
            case_id=case_id,
            medication_id=None,
            field=None,
            action="confirm_check" if action == "confirm" else "reopen_check",
            new_value=text[:500],
            check_key=key,
        )
        event = _append_audit(event, reviews, signer)
    return event


def settled_history_checks(
    case_id: str, *, reviews: Path | None = None
) -> dict[str, dict[str, Any]]:
    """The checks a person has confirmed and not taken back, by key.

    Read from the audit log, which is the only place this is kept. Starting
    the review over reopens every check, like every other decision.
    """

    return settled_from(read_audit(case_id, reviews=reviews, limit=100_000))


def settled_from(events: list[AuditEvent]) -> dict[str, dict[str, Any]]:
    """Who settled each check, from a case's audit events, oldest first.

    A check a doctor cleared carries ``cleared`` and the reason. A reviewer's
    confirmation never replaces a doctor's clearance.
    """

    settled: dict[str, dict[str, Any]] = {}
    for event in events:
        if event.action == "reset":
            settled.clear()
        elif not event.check_key:
            continue
        elif event.action == "confirm_check":
            if not settled.get(event.check_key, {}).get("cleared"):
                settled[event.check_key] = {"by": event.reviewer, "at": event.ts}
        elif event.action == "clear_warning":
            settled[event.check_key] = {
                "by": event.reviewer,
                "name": event.signer_name,
                "at": event.ts,
                "cleared": True,
                "reason": event.note,
            }
        elif event.action in {"reopen_check", "restore_warning"}:
            settled.pop(event.check_key, None)
    return settled


def record_event(
    case_id: str,
    *,
    action: str,
    reviewer: str,
    signer: Signer | None = None,
    key: str | None = None,
    text: str | None = None,
    note: str | None = None,
    medication_id: str | None = None,
    field: str | None = None,
    outputs: Path | None = None,
    reviews: Path | None = None,
) -> AuditEvent:
    """Append one event that changes no value: a doctor's sign-off, a cleared
    warning, an answer on a prescription. Only the log changes."""

    with _saving(reviews):
        load_for_review(case_id, outputs=outputs, reviews=reviews)
        event = AuditEvent(
            id=str(uuid.uuid4()),
            ts=_now(),
            reviewer=reviewer_name(reviewer),
            case_id=case_id,
            medication_id=medication_id,
            field=field,
            action=action,  # type: ignore[arg-type]
            new_value=text[:500] if text else None,
            check_key=key,
            note=" ".join(note.split())[:500] if note else None,
        )
        return _append_audit(event, reviews, signer)


def read_audit(
    case_id: str | None = None,
    *,
    reviews: Path | None = None,
    limit: int = 50,
) -> list[AuditEvent]:
    # Newest first, stopping once there are enough. The quick text test skips
    # other cases' lines before the slower full parse.
    marker = None if case_id is None else json.dumps(case_id)
    events: list[AuditEvent] = []
    for line in store_for(reviews).newest_first("audit", case_id=case_id):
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


def change_log(
    case_id: str, *, reviews: Path | None = None, newest: int | None = None
) -> dict:
    """The case's change log with every signature checked.

    ``audit`` is the entries, oldest first, each with a short signature code
    and whether its signature checks out. ``signatures`` counts the whole
    log, also when only the ``newest`` entries are returned.
    """

    events = read_audit(case_id, reviews=reviews, limit=100_000)
    statuses = check_events(events, key=signing_key(reviews))
    entries = [
        {
            **event.model_dump(mode="json"),
            "signature_code": signature_code(event.signature),
            "signature_status": status,
            "signature_note": STATUS_TEXT[status],
        }
        for event, status in zip(events, statuses, strict=True)
    ]
    return {
        "audit": entries[-newest:] if newest else entries,
        "signatures": summarize(statuses),
    }


def _machine_field(
    case_id: str, medication_id: str, field: FieldName, outputs: Path | None
) -> FieldValue:
    path = extraction_path(case_id, outputs)
    if not path.is_file():
        raise ValueError("The original extraction is missing, so there is nothing to undo to")
    original = Extraction.model_validate_json(read_text(path))
    for medication in original.medications:
        if medication.id == medication_id:
            return medication.field(field)
    raise ValueError("This medication is not in the original extraction")


def _save_review(extraction: Extraction, reviews: Path | None) -> None:
    text = json.dumps(extraction.model_dump(mode="json"), indent=2) + "\n"
    store_for(reviews).write(extraction.case_id, "review", text)


def _append_audit(
    event: AuditEvent, reviews: Path | None, signer: Signer | None = None
) -> AuditEvent:
    """Sign the entry and write it. Called with the save lock held, so the
    entry it is tied to is still the newest one on the case."""

    newest = read_audit(event.case_id, reviews=reviews, limit=1)
    signed = sign_event(
        event,
        key=signing_key(reviews),
        previous=newest[-1].signature if newest else None,
        signer=signer,
    )
    store_for(reviews).append("audit", signed.model_dump_json(), case_id=signed.case_id)
    return signed


def _now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()
