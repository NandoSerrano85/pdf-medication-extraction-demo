"""Run extraction for one case and write schema-validated JSON and CSV."""

from __future__ import annotations

import csv
import json
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import jsonschema

from medextract import DISCLAIMER
from medextract.clinical import evaluate_rules
from medextract.fields import assemble_medication
from medextract.llm import payload_to_raw, resolve_provider, run_extraction
from medextract.models import FIELDS, Extraction, FieldName, Medication
from medextract.paths import (
    fixtures_dir,
    inbox_dir,
    output_dir,
    samples_dir,
    schema_path,
    write_text_atomic,
)
from medextract.pdftext import DOCUMENT_SUFFIXES, PageText, read_pdf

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
    pages = read_pdf(pdf_path)
    fixture = _load_fixture(case_id) if chosen == "offline" else None
    raw_meds, usage, warnings = run_extraction(
        pages,
        provider=chosen,
        case_id=case_id,
        fixture=fixture,
    )
    medications = _medications_from_raw(raw_meds, page_count=len(pages))
    medications = _flag_dose_conflicts(medications)
    medications = _flag_handwriting(medications, pages)
    for page in pages:
        for note in page.notes:
            warnings.append(f"Page {page.number}, handwriting: {note}.")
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
    )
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
            written.append(Extraction.model_validate_json(target.read_text(encoding="utf-8")))
            continue
        pdf = samples_dir() / case["file"]
        extraction = extract_pdf(pdf, provider=provider, case_id=case["case_id"])
        write_outputs(extraction, destination)
        written.append(extraction)
    return written


def case_id_for(pdf: Path) -> str:
    """Turn any file name into a case id: ``Case File (2).pdf`` -> ``case-file-2``."""

    slug = re.sub(r"[^a-z0-9]+", "-", pdf.stem.lower()).strip("-")[:81]
    if not slug:
        raise ValueError(f"Cannot make a case id from the file name {pdf.name!r}.")
    return slug


def extract_folder(
    folder: Path,
    *,
    provider: str | None = None,
    destination: Path | None = None,
    inbox: Path | None = None,
) -> tuple[list[Extraction], list[tuple[str, str]]]:
    """Extract every PDF and image in a folder. Returns the extractions and the failures.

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
    pdfs = sorted(path for path in folder.iterdir() if path.suffix.lower() in DOCUMENT_SUFFIXES)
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
    schema = json.loads(schema_file.read_text(encoding="utf-8"))
    jsonschema.validate(extraction.model_dump(mode="json"), schema)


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
    return Extraction.model_validate_json(path.read_text(encoding="utf-8"))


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


def _flag_handwriting(medications: list[Medication], pages: list[PageText]) -> list[Medication]:
    """Send every value read from a handwritten page to a person.

    The reader's own score is not a safe gate: it is confident about
    "10 mq" and about a drug name that is one letter off. A handwritten
    value is therefore never accepted by the machine alone.
    """

    handwritten = {page.number for page in pages if page.kind == "handwriting"}
    if not handwritten:
        return medications
    flagged: list[Medication] = []
    for medication in medications:
        updates = {}
        for name in FIELDS:
            value = medication.field(name)
            if value.page not in handwritten or not (value.raw or value.normalized):
                continue
            reasons = list(value.reasons)
            if HANDWRITING_REASON not in reasons:
                reasons.append(HANDWRITING_REASON)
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
    with path.open("w", encoding="utf-8", newline="") as handle:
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
