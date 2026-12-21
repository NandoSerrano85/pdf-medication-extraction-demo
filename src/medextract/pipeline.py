"""Run extraction for one case and write schema-validated JSON and CSV."""

from __future__ import annotations

import csv
import io
import json
import os
import re
import shutil
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

import jsonschema
import jsonschema.exceptions
import jsonschema.protocols
import jsonschema.validators

from medextract import DISCLAIMER, scan
from medextract.clinical import evaluate_rules
from medextract.fields import assemble_medication
from medextract.history import build_history
from medextract.llm import payload_to_raw, resolve_provider, run_extraction
from medextract.models import FIELDS, Extraction, FieldName, Medication
from medextract.nameguard import name_guard
from medextract.normalize import either_order_readings, reading_dates_of
from medextract.opioids import liquid_strength, opioid_view
from medextract.orderdetails import order_details
from medextract.packet import check_packet, check_pages
from medextract.paths import (
    fixtures_dir,
    inbox_dir,
    output_dir,
    read_text,
    samples_dir,
    schema_path,
    seal_in_place,
    write_bytes_atomic,
    write_text_atomic,
)
from medextract.pdftext import DOCUMENT_SUFFIXES, PageText, read_pdf

INPUT_SUFFIXES = DOCUMENT_SUFFIXES

_CASE_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,80}$")


def extract_pdf(
    pdf_path: Path,
    *,
    provider: str | None = None,
    case_id: str | None = None,
) -> Extraction:
    case_id = case_id or pdf_path.stem
    if not _CASE_ID.match(case_id):
        raise ValueError(f"Case id {case_id!r} must be lowercase letters, numbers, and hyphens.")
    chosen = resolve_provider(provider)
    pages = read_document(pdf_path)
    fixture = _load_fixture(case_id) if chosen == "offline" else None
    # A page that only repeats an earlier one is read once. It stays in the
    # packet and on the screen.
    packet = check_pages([(page.number, page.text) for page in pages])
    copies = {item["page"] for item in packet["copies"]}
    # Numeric dates are read the way this document writes them.
    with reading_dates_of([page.text for page in pages]) as dates_written:
        raw_meds, usage, warnings = run_extraction(
            [page for page in pages if page.number not in copies],
            provider=chosen,
            case_id=case_id,
            fixture=fixture,
        )
        medications = _medications_from_raw(raw_meds, page_count=len(pages))
    medications = _flag_date_order(medications, dates_written)
    if dates_written != "month_first":
        warnings.append(_DATE_WARNINGS[dates_written])
    medications = _flag_liquid_strength(medications)
    medications = _flag_dose_conflicts(medications)
    medications = _flag_for_a_person(medications, pages)
    medications = _flag_other_patient(medications, packet)
    warnings.extend(_packet_warnings(packet))
    for page in pages:
        for note in page.notes:
            warnings.append(f"Page {page.number}: {note}.")
    if not medications:
        warnings.append("No medications were extracted.")
    extraction = Extraction(
        case_id=case_id,
        synthetic=True,
        disclaimer=DISCLAIMER,
        source_file=pdf_path.name,
        mode=chosen,  # type: ignore[arg-type]
        model=usage.model,
        extracted_at=datetime.now(UTC).replace(microsecond=0).isoformat(),
        page_count=len(pages),
        pages=[
            {
                "page": page.number,
                "kind": page.kind,
                "char_count": len(page.text),
                "text": page.text,
            }
            for page in pages
        ],
        medications=medications,
        usage=usage,
        warnings=warnings,
        ocr_words={
            str(page.number): [dict(word) for word in page.words] for page in pages if page.words
        },
        voice_segments=[dict(segment) for page in pages for segment in page.segments],
    )
    extraction = _flag_from_history(extraction)
    validate_against_schema(extraction)
    return extraction


def extract_samples(
    *,
    provider: str | None = None,
    destination: Path | None = None,
    only_missing: bool = False,
) -> list[Extraction]:
    manifest = load_manifest()
    destination = destination or output_dir()
    written: list[Extraction] = []
    for case in manifest:
        target = destination / case["case_id"] / "extraction.json"
        if only_missing and target.is_file():
            written.append(Extraction.model_validate_json(read_text(target)))
            continue
        pdf = samples_dir() / case["file"]
        extraction = extract_pdf(pdf, provider=provider, case_id=case["case_id"])
        write_outputs(extraction, destination)
        written.append(extraction)
    return written


def read_document(path: Path) -> list[PageText]:
    """Pages of a PDF or an image."""

    return read_pdf(path)


def case_id_for(pdf: Path) -> str:
    """Turn any file name into a case id: ``Case File (2).pdf`` -> ``case-file-2``."""

    slug = re.sub(r"[^a-z0-9]+", "-", pdf.stem.lower()).strip("-")[:81]
    if not slug:
        raise ValueError(f"Cannot make a case id from the file name {pdf.name!r}.")
    return slug


LOCKED_SUFFIX = ".locked"
DROP_KEY_ENV = "MEDEXTRACT_DROP_KEY_FILE"


def _open_locked_drops(folder: Path) -> list[tuple[str, str]]:
    """Turn files locked by their sender (``name.pdf.locked``) into stored files.

    A sender locks a file with the drop folder's public key before it leaves
    their machine, so it is unreadable on the way and while it waits. It is
    unlocked here in memory and written straight into encrypted storage.
    """

    import io

    from medextract.backup import BackupError, open_stream

    problems: list[tuple[str, str]] = []
    for locked in sorted(folder.glob(f"*{LOCKED_SUFFIX}")):
        inner = locked.with_suffix("")
        try:
            if inner.suffix.lower() not in INPUT_SUFFIXES:
                raise ValueError("The file inside is not a PDF, photo or recording.")
            if inner.exists():
                raise ValueError(f"{inner.name} is already here.")
            key_file = os.environ.get(DROP_KEY_ENV)
            if not key_file:
                raise ValueError(f"Set {DROP_KEY_ENV} to the drop folder's private key.")
            opened = io.BytesIO()
            with locked.open("rb") as handle:
                open_stream(handle, opened, Path(key_file))
            # Scanned once it can be read, and before it is stored. A file
            # the scanner stops stays locked where it is.
            scan.check(opened.getvalue())
            write_bytes_atomic(inner, opened.getvalue())
            locked.unlink()
        except (BackupError, scan.ScanError, ValueError, OSError) as exc:
            problems.append((locked.name, str(exc) or exc.__class__.__name__))
    return problems


def extract_folder(
    folder: Path,
    *,
    provider: str | None = None,
    destination: Path | None = None,
    inbox: Path | None = None,
) -> tuple[list[Extraction], list[tuple[str, str]]]:
    """Extract every PDF, image and recording in a folder. Returns the extractions and the failures.

    One unreadable file does not stop the rest. A PDF from outside the inbox
    is copied into it, because the review screen renders pages from there.
    """

    if not folder.is_dir():
        raise FileNotFoundError(f"{folder} is not a folder.")
    inbox = inbox or inbox_dir()
    taken = {case["case_id"] for case in load_manifest()}
    done: list[Extraction] = []
    failed: list[tuple[str, str]] = []
    seen: dict[str, str] = {}
    failed.extend(_open_locked_drops(folder))
    pdfs = sorted(path for path in folder.iterdir() if path.suffix.lower() in INPUT_SUFFIXES)
    for pdf in pdfs:
        try:
            case_id = case_id_for(pdf)
            if case_id in taken:
                raise ValueError(f"The case id {case_id!r} is already used by a sample case.")
            if case_id in seen:
                raise ValueError(f"Same case id as {seen[case_id]!r}. Rename one of the files.")
            seen[case_id] = pdf.name
            extraction = extract_pdf(pdf, provider=provider, case_id=case_id)
        except Exception as exc:  # noqa: BLE001 - report the file and keep going
            failed.append((pdf.name, str(exc) or exc.__class__.__name__))
            continue
        if pdf.parent.resolve() != inbox.resolve():
            inbox.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(pdf, inbox / pdf.name)
        # With a data key configured, the document is kept encrypted from
        # here on. Pages and playback are decrypted in memory when asked for.
        seal_in_place(inbox / pdf.name)
        write_outputs(extraction, destination)
        done.append(extraction)
    return done, failed


def write_outputs(extraction: Extraction, destination: Path | None = None) -> Path:
    root = destination or output_dir()
    folder = root / extraction.case_id
    folder.mkdir(parents=True, exist_ok=True)
    payload = extraction.model_dump(mode="json")
    json_path = folder / "extraction.json"
    write_text_atomic(json_path, json.dumps(payload, indent=2) + "\n")
    _write_csv(folder / "medications.csv", extraction)
    write_text_atomic(
        folder / "findings.json",
        json.dumps(evaluate_rules(extraction), indent=2) + "\n",
    )
    write_text_atomic(
        folder / "packet.json",
        json.dumps(check_packet(extraction), indent=2) + "\n",
    )
    write_text_atomic(
        folder / "history.json",
        json.dumps(build_history(extraction), indent=2) + "\n",
    )
    write_text_atomic(
        folder / "opioids.json",
        json.dumps(opioid_view(extraction), indent=2) + "\n",
    )
    write_text_atomic(
        folder / "order_details.json",
        json.dumps(order_details(extraction), indent=2) + "\n",
    )
    write_text_atomic(
        folder / "name_guard.json",
        json.dumps(name_guard(extraction), indent=2) + "\n",
    )
    if extraction.ocr_words:
        write_text_atomic(
            folder / "ocr_boxes.json",
            json.dumps({"pages": extraction.ocr_words}, indent=2) + "\n",
        )
    return json_path


def validate_against_schema(extraction: Extraction) -> None:
    schema_file = schema_path()
    if not schema_file.is_file():
        raise FileNotFoundError(f"Missing JSON schema at {schema_file}")
    validator = _schema_validator(str(schema_file), schema_file.stat().st_mtime)
    error = jsonschema.exceptions.best_match(
        validator.iter_errors(extraction.model_dump(mode="json"))
    )
    if error is not None:
        raise error


@lru_cache(maxsize=4)
def _schema_validator(path: str, mtime: float) -> jsonschema.protocols.Validator:
    """The schema, read and checked once per file version, not once per case."""

    del mtime
    schema = json.loads(Path(path).read_text(encoding="utf-8"))
    validator_class = jsonschema.validators.validator_for(schema)
    validator_class.check_schema(schema)
    return validator_class(schema)


def load_manifest() -> list[dict[str, Any]]:
    path = samples_dir() / "manifest.json"
    if not path.is_file():
        pdfs = sorted(samples_dir().glob("*.pdf"))
        return [
            {
                "case_id": pdf.stem,
                "file": pdf.name,
                "title": pdf.stem,
                "summary": "",
                "synthetic": True,
            }
            for pdf in pdfs
        ]
    data = json.loads(path.read_text(encoding="utf-8"))
    cases = data["cases"] if isinstance(data, dict) else data
    return list(cases)


def load_extraction(case_id: str, destination: Path | None = None) -> Extraction:
    path = (destination or output_dir()) / case_id / "extraction.json"
    if not path.is_file():
        raise FileNotFoundError(
            f"No extraction for {case_id}. Run: python -m medextract extract --all"
        )
    return Extraction.model_validate_json(read_text(path))


def _medications_from_raw(raw_meds: list[dict], *, page_count: int) -> list[Medication]:
    used: set[str] = set()
    medications: list[Medication] = []
    ordered = sorted(
        raw_meds,
        key=lambda item: (
            item.get("source_page") or 0,
            item.get("_order") or 0,
        ),
    )
    for item in ordered:
        raw_fields: dict[FieldName, tuple[str | None, int | None, str | None]] = {}
        pages = item.get("field_pages") or {}
        sources = item.get("field_sources") or {}
        fallback = item.get("source_text") or ""
        fallback_page = item.get("source_page")
        for name in FIELDS:
            value = item.get(name)
            if isinstance(value, str):
                value = value.strip() or None
            page = pages.get(name)
            source = sources.get(name)
            raw_fields[name] = (
                value if isinstance(value, str) else None,
                page if isinstance(page, int) else None,
                source if isinstance(source, str) else None,
            )
        medication = assemble_medication(
            raw_fields,
            page_count=page_count,
            used_ids=used,
            fallback_source=fallback if isinstance(fallback, str) else "",
            fallback_page=fallback_page if isinstance(fallback_page, int) else None,
        )
        if medication is not None:
            medications.append(medication)
    return medications


def _flag_dose_conflicts(medications: list[Medication]) -> list[Medication]:
    grouped: dict[str, list[Medication]] = {}
    for medication in medications:
        key = medication.medication_name.normalized or ""
        grouped.setdefault(key, []).append(medication)
    conflicts = {
        name
        for name, group in grouped.items()
        if len({item.dose.normalized for item in group if item.dose.normalized}) > 1
    }
    if not conflicts:
        return medications
    flagged: list[Medication] = []
    for medication in medications:
        if (medication.medication_name.normalized or "") not in conflicts:
            flagged.append(medication)
            continue
        reasons = list(medication.dose.reasons)
        message = "multiple doses recorded for this name"
        if message not in reasons:
            reasons.append(message)
        dose = medication.dose.model_copy(
            update={
                "validation_status": "needs_review",
                "review_required": True,
                "reasons": reasons,
            }
        )
        flagged.append(
            medication.model_copy(
                update={
                    "dose": dose,
                    "validation_status": "needs_review",
                    "review_required": True,
                }
            )
        )
    return flagged


HANDWRITING_REASON = "read from handwriting, check it against the page"
VOICE_REASON = "heard in a voice note, check it against the recording"
_PERSON_REASONS = {"handwriting": HANDWRITING_REASON, "voice": VOICE_REASON}


_DATE_WARNINGS = {
    "day_first": (
        "This document writes dates day first (for example 15/01/2024), so a date like "
        "03/04/2025 was read as 3 April. Each such start date is flagged for a person."
    ),
    "mixed": (
        "This document writes some dates day first and some month first. A date like "
        "03/04/2025 was read month first and is flagged for a person."
    ),
}
_DATE_REASONS = {
    "day_first": "read day first, like the other dates in this document, check the date",
    "mixed": "this document mixes day-first and month-first dates, check the date",
}


def _flag_field(medication: Medication, name: FieldName, reason: str) -> Medication:
    value = medication.field(name)
    reasons = list(value.reasons)
    if reason not in reasons:
        reasons.append(reason)
    flagged = value.model_copy(
        update={"validation_status": "needs_review", "review_required": True, "reasons": reasons}
    )
    return medication.model_copy(
        update={name: flagged, "validation_status": "needs_review", "review_required": True}
    )


def _flag_date_order(medications: list[Medication], written: str) -> list[Medication]:
    """Send a start date to a person when its day and month could be swapped
    and the document does not plainly write dates month first."""

    reason = _DATE_REASONS.get(written)
    if reason is None:
        return medications
    flagged = []
    for medication in medications:
        cell = medication.start_date
        written = " ".join(
            part for part in (cell.raw, cell.source_text, medication.source_text) if part
        )
        if cell.normalized and cell.normalized in either_order_readings(written):
            medication = _flag_field(medication, "start_date", reason)
        flagged.append(medication)
    return flagged


def _flag_liquid_strength(medications: list[Medication]) -> list[Medication]:
    """Send a dose to a person when its line gives a strength per mL.

    "Morphine 10 mg/5 mL, take 2.5 mL" has a strength (10 mg in 5 mL) and an
    amount taken (2.5 mL, which is 5 mg). The dose that was read may be the
    strength, so a person checks it.
    """

    return [
        _flag_field(medication, "dose", _LIQUID_REASON)
        if (medication.dose.raw or medication.dose.normalized)
        and liquid_strength(medication.source_text) is not None
        else medication
        for medication in medications
    ]


_LIQUID_REASON = (
    "the line gives a strength per mL, so this may be the strength and not the amount taken"
)


def _flag_for_a_person(medications: list[Medication], pages: list[PageText]) -> list[Medication]:
    """Send every value read from handwriting or heard in a voice note to a person.

    The reader's own score is not a safe gate: it is confident about
    "10 mq" and about a drug name that is one letter off, and a speech model
    is as sure of "fifteen" as of "fifty". Such a value is therefore never
    accepted by the machine alone.
    """

    why = {
        page.number: _PERSON_REASONS[page.kind]
        for page in pages
        if page.kind in _PERSON_REASONS
    }
    if not why:
        return medications
    flagged: list[Medication] = []
    for medication in medications:
        updates = {}
        for name in FIELDS:
            value = medication.field(name)
            if value.page not in why or not (value.raw or value.normalized):
                continue
            reasons = list(value.reasons)
            if why[value.page] not in reasons:
                reasons.append(why[value.page])
            updates[name] = value.model_copy(
                update={
                    "validation_status": "needs_review",
                    "review_required": True,
                    "reasons": reasons,
                }
            )
        if updates:
            medication = medication.model_copy(
                update={**updates, "validation_status": "needs_review", "review_required": True}
            )
        flagged.append(medication)
    return flagged


def _packet_warnings(packet: dict[str, Any]) -> list[str]:
    warnings = []
    for group in packet["copy_groups"]:
        pages = ", ".join(str(page) for page in group["copies"])
        many = len(group["copies"]) > 1
        warnings.append(
            f"Page{'s' if many else ''} {pages} {'are copies' if many else 'is a copy'} of "
            f"page {group['page']} and {'were' if many else 'was'} read once."
        )
    warnings.extend(item["reason"] for item in packet["other_patient"])
    warnings.extend(item["reason"] for item in packet["missing"])
    return warnings


def _flag_other_patient(medications: list[Medication], packet: dict[str, Any]) -> list[Medication]:
    """Send every value read from another patient's page to a person."""

    other = {item["page"]: item for item in packet["other_patient"]}
    if not other:
        return medications
    flagged: list[Medication] = []
    for medication in medications:
        page = medication.medication_name.page
        if page not in other:
            flagged.append(medication)
            continue
        who = other[page]["name"] or "another patient"
        reason = f"page {page} is for {who}, not {packet['patient']}"
        name = medication.medication_name
        flagged.append(
            medication.model_copy(
                update={
                    "medication_name": name.model_copy(
                        update={
                            "validation_status": "needs_review",
                            "review_required": True,
                            "reasons": [*name.reasons, reason],
                        }
                    ),
                    "validation_status": "needs_review",
                    "review_required": True,
                }
            )
        )
    return flagged


def _flag_from_history(extraction: Extraction) -> Extraction:
    """Send a stopped drug, or a dose a later page replaced, to a person.

    The extractor reads one order at a time, so it keeps a drug that a later
    page stops without repeating the dose, and it keeps an old dose beside
    the new one. The medication history sees the whole file. Nothing is
    removed here: the row stays, with the reason and the page to check.
    """

    timelines = {drug["name"]: drug for drug in build_history(extraction)["drugs"]}
    flagged: list[Medication] = []
    for medication in extraction.medications:
        timeline = timelines.get(medication.medication_name.normalized or "")
        field: FieldName | None = None
        reason = ""
        if timeline is None:
            flagged.append(medication)
            continue
        last = timeline["events"][-1]
        current = timeline["current"]
        if timeline["status"] == "stopped":
            field = "medication_name"
            reason = f"page {last['page']} says this was stopped, check the medication history"
        elif (
            current
            and medication.dose.normalized
            and current["dose"] != medication.dose.normalized
        ):
            field = "dose"
            reason = (
                f"the medication history shows {current['dose']} as the latest dose, "
                "this may be an earlier one"
            )
        if field is None or reason in medication.field(field).reasons:
            flagged.append(medication)
            continue
        cell = medication.field(field)
        flagged.append(
            medication.model_copy(
                update={
                    field: cell.model_copy(
                        update={
                            "validation_status": "needs_review",
                            "review_required": True,
                            "reasons": [*cell.reasons, reason],
                        }
                    ),
                    "validation_status": "needs_review",
                    "review_required": True,
                }
            )
        )
    return extraction.model_copy(update={"medications": flagged})


def _load_fixture(case_id: str) -> dict[str, Any] | None:
    path = fixtures_dir() / f"{case_id}.json"
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict) and "medications" in data:
        # Validate the shape early so a bad fixture fails loudly.
        payload_to_raw(data)
        return data
    raise ValueError(f"Fixture {path} must be a JSON object with a medications array.")


def _write_csv(path: Path, extraction: Extraction) -> None:
    columns = [
        "case_id",
        "medication_id",
        "medication_name",
        "dose",
        "frequency",
        "start_date",
        "prescriber",
        "name_page",
        "dose_page",
        "frequency_page",
        "start_date_page",
        "prescriber_page",
        "source_page",
        "source_text",
        "validation_status",
        "review_required",
        "human_status",
        "mode",
        "estimated_cost_usd",
        "hypothetical_cost",
        "synthetic",
    ]
    with io.StringIO(newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for medication in extraction.medications:
            human = _rollup_human(medication)
            writer.writerow(
                {
                    "case_id": extraction.case_id,
                    "medication_id": medication.id,
                    "medication_name": _cell(medication.medication_name),
                    "dose": _cell(medication.dose),
                    "frequency": _cell(medication.frequency),
                    "start_date": _cell(medication.start_date),
                    "prescriber": _cell(medication.prescriber),
                    "name_page": medication.medication_name.page or "",
                    "dose_page": medication.dose.page or "",
                    "frequency_page": medication.frequency.page or "",
                    "start_date_page": medication.start_date.page or "",
                    "prescriber_page": medication.prescriber.page or "",
                    "source_page": medication.source_page or "",
                    "source_text": medication.source_text,
                    "validation_status": medication.validation_status,
                    "review_required": str(medication.review_required).lower(),
                    "human_status": human,
                    "mode": extraction.mode,
                    "estimated_cost_usd": extraction.usage.estimated_cost_usd,
                    "hypothetical_cost": str(extraction.usage.hypothetical).lower(),
                    "synthetic": "true",
                }
            )
        write_text_atomic(path, handle.getvalue())


def _cell(field) -> str:
    if field.normalized:
        return field.normalized
    return field.raw or ""


def _rollup_human(medication: Medication) -> str:
    statuses = [medication.field(name).human_status for name in FIELDS]
    if any(status == "rejected" for status in statuses):
        return "rejected"
    if any(status == "edited" for status in statuses):
        return "edited"
    if all(status == "approved" for status in statuses):
        return "approved"
    return "pending"
