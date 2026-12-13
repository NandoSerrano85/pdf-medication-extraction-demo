"""Deterministic medication extractor used when no API key is set.

It is a line-and-sentence parser, not a recorded answer key. It keeps an
order only when a drug-like name sits next to a numeric dose with a unit, and
it drops lines that say the order was discontinued or not prescribed. Prose
that spells a dose out in words ("twenty five mg") is missed on purpose:
the eval measures that miss instead of papering over it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from medextract.normalize import (
    DOSE_RE,
    normalize_date,
    normalize_dose,
    normalize_frequency,
    normalize_name,
    normalize_prescriber,
)
from medextract.pdftext import PageText

_NAME = (
    r"[A-Za-z]{3,}(?:-[A-Za-z]{3,})?"
    r"(?:\s+[A-Za-z]{3,}(?:-[A-Za-z]{3,})?){0,3}"
)
_DOSE = DOSE_RE.pattern
_LINE_RE = re.compile(
    rf"^\s*(?:\d+[\.\)\-]\s+|[-*•]\s+)?(?P<name>{_NAME})\s+(?P<dose>{_DOSE})(?P<rest>.*)$",
    re.IGNORECASE,
)
_NARRATIVE_RE = re.compile(
    rf"\b(?:started|start|continued|continue|prescribed|initiated|added|take|takes)\s+"
    rf"(?P<name>{_NAME})\s+(?P<dose>{_DOSE})",
    re.IGNORECASE,
)
# "Lipitor (atorvastatin) 40mg": a brand name with the generic in brackets.
_BRAND_RE = re.compile(
    rf"^\s*(?:\d+[\.\)\-]\s+|[-*•]\s+)?{_NAME}\s*\(\s*(?P<name>{_NAME})\s*\)\s*"
    rf"(?P<dose>{_DOSE})(?P<rest>.*)$",
    re.IGNORECASE,
)
# Discharge summaries prefix each order with what happened to it.
_ACTION_PREFIX = re.compile(
    r"^\s*(?:continue|continued|new|changed|change|resume|resumed|increased|decreased)\s*:\s*",
    re.IGNORECASE,
)
# A table whose cells come out of the PDF one per line: a name alone on a
# line, then a dose alone on the next.
_NAME_ONLY = re.compile(rf"^\s*(?P<name>{_NAME})\s*$", re.IGNORECASE)
_DOSE_ONLY = re.compile(rf"^\s*(?P<dose>{_DOSE})\s*$", re.IGNORECASE)
_MAX_ROW_CELLS = 6
_PRESCRIBER_LINE = re.compile(
    r"\b(?:Ordering provider|Attending|Prescriber)\s*[:\-]\s*"
    r"(Dr\.?\s+[A-Za-z]+(?:\s+[A-Za-z]+){1,2})",
    re.IGNORECASE,
)
# Clip a narrative window at the next order. Do not treat a year or an ISO
# date ("2025." / "2025-02-11.") as a numbered list item.
_NEXT_ORDER = re.compile(
    r"\b(?:started|continued|continue|prescribed|initiated)\b",
    re.IGNORECASE,
)


@dataclass
class RawHit:
    name: str
    dose: str
    window: str
    page: int
    source_text: str
    order: int
    prescriber: str | None = None
    prescriber_source: str | None = None
    prescriber_page: int | None = None
    extras: dict = field(default_factory=dict)


def extract_rules(pages: list[PageText]) -> list[dict]:
    """Return raw medication dicts in reading order, deduped by name and dose."""

    hits: list[RawHit] = []
    order = 0
    for page in pages:
        header = _page_prescriber(page.text)
        lines = page.text.splitlines()
        for index, line in enumerate(lines):
            if _skipped(line):
                continue
            row = _table_row(lines, index)
            if row is not None:
                name, dose, window = row
                hits.append(
                    RawHit(
                        name=name,
                        dose=dose,
                        window=window,
                        page=page.number,
                        source_text=window[:300],
                        order=order,
                    )
                )
                order += 1
                continue
            text = _ACTION_PREFIX.sub("", line.strip())
            match = _BRAND_RE.match(text) or _LINE_RE.match(text)
            if not match:
                continue
            window = _line_window(lines, index)
            if _skipped(window):
                continue
            name = match.group("name")
            if normalize_name(name) is None:
                continue
            hits.append(
                RawHit(
                    name=name,
                    dose=match.group("dose"),
                    window=window,
                    page=page.number,
                    source_text=_citation(window),
                    order=order,
                )
            )
            order += 1

        flat = " ".join(page.text.split())
        for match in _NARRATIVE_RE.finditer(flat):
            tail = flat[match.end() : match.end() + 220]
            cut = _NEXT_ORDER.search(tail)
            if cut and cut.start() > 0:
                tail = tail[: cut.start()]
            window = f"{match.group(0)}{tail}"
            if _skipped(window):
                continue
            name = match.group("name")
            if normalize_name(name) is None:
                continue
            # Skip a narrative hit that repeats a line we already took.
            if any(
                hit.page == page.number
                and normalize_name(hit.name) == normalize_name(name)
                and normalize_dose(hit.dose) == normalize_dose(match.group("dose"))
                for hit in hits
            ):
                continue
            hits.append(
                RawHit(
                    name=name,
                    dose=match.group("dose"),
                    window=window,
                    page=page.number,
                    source_text=_citation(window),
                    order=order,
                )
            )
            order += 1

        if header is not None:
            label, source = header
            for hit in hits:
                if hit.page != page.number or hit.prescriber:
                    continue
                if normalize_prescriber(hit.window):
                    continue
                hit.prescriber = label
                hit.prescriber_source = source
                hit.prescriber_page = page.number

    kept = _dedupe(hits)
    return [_to_raw(hit) for hit in kept]


def _to_raw(hit: RawHit) -> dict:
    frequency = normalize_frequency(hit.window)
    start = normalize_date(hit.window)
    prescriber = normalize_prescriber(hit.window)
    prescriber_source = hit.source_text if prescriber else None
    prescriber_page = hit.page if prescriber else None
    if prescriber is None and hit.prescriber:
        prescriber = hit.prescriber
        prescriber_source = hit.prescriber_source
        prescriber_page = hit.prescriber_page
    return {
        "medication_name": hit.name,
        "dose": hit.dose,
        "frequency": frequency,
        "start_date": start,
        "prescriber": prescriber,
        "source_page": hit.page,
        "source_text": hit.source_text,
        "field_pages": {
            "medication_name": hit.page,
            "dose": hit.page,
            "frequency": hit.page if frequency else None,
            "start_date": hit.page if start else None,
            "prescriber": prescriber_page if prescriber else None,
        },
        "field_sources": {
            "medication_name": hit.source_text,
            "dose": hit.source_text,
            "frequency": hit.source_text if frequency else None,
            "start_date": hit.source_text if start else None,
            "prescriber": prescriber_source if prescriber else None,
        },
        "_order": hit.order,
    }


def _dedupe(hits: list[RawHit]) -> list[RawHit]:
    """Keep the fullest record for each name.

    Same name and same normalized dose: keep the record with more filled
    fields, then the later page (the reconciled list in these packets).
    A fragment with no usable dose is dropped when a dosed record exists.
    Differing doses are kept so a real titration is not erased, and the
    caller can flag the pair.
    """

    groups: dict[str, list[RawHit]] = {}
    for hit in hits:
        key = normalize_name(hit.name) or hit.name.lower()
        groups.setdefault(key, []).append(hit)

    kept: list[RawHit] = []
    for bucket in groups.values():
        dosed = [hit for hit in bucket if normalize_dose(hit.dose)]
        use = dosed or bucket
        by_dose: dict[str, list[RawHit]] = {}
        for hit in use:
            by_dose.setdefault(normalize_dose(hit.dose) or "", []).append(hit)
        for group in by_dose.values():
            kept.append(max(group, key=_rank))
    kept.sort(key=lambda hit: (hit.page, hit.order))
    return kept


def _rank(hit: RawHit) -> tuple[int, int, int]:
    filled = 2  # name and dose, both required to be here
    if normalize_frequency(hit.window):
        filled += 1
    if normalize_date(hit.window):
        filled += 1
    if normalize_prescriber(hit.window) or hit.prescriber:
        filled += 1
    return (filled, hit.page, -hit.order)


def _is_row_start(lines: list[str], index: int) -> bool:
    if index + 1 >= len(lines):
        return False
    name = _NAME_ONLY.match(lines[index])
    return bool(
        name
        and normalize_name(name.group("name")) is not None
        and _DOSE_ONLY.match(lines[index + 1])
    )


def _table_row(lines: list[str], index: int) -> tuple[str, str, str] | None:
    """Read one table row whose cells sit on consecutive lines."""

    if not _is_row_start(lines, index):
        return None
    end = index + 2
    while end < len(lines) and end < index + _MAX_ROW_CELLS:
        if _is_row_start(lines, end) or not lines[end].strip():
            break
        end += 1
    cells = [line.strip() for line in lines[index:end]]
    if _skipped(" ".join(cells)):
        return None
    return cells[0], cells[1], " ".join(cells)


def _line_window(lines: list[str], index: int) -> str:
    parts = [lines[index].strip()]
    if index + 1 < len(lines) and re.match(
        r"\s*(start date|prescriber|ordered by|provider)\b",
        lines[index + 1],
        re.IGNORECASE,
    ):
        parts.append(lines[index + 1].strip())
    return " ".join(parts)


def _page_prescriber(text: str) -> tuple[str, str] | None:
    for line in text.splitlines():
        match = _PRESCRIBER_LINE.search(line)
        if not match:
            continue
        tidy = normalize_prescriber(match.group(0))
        if tidy:
            return tidy, line.strip()[:300]
    return None


_ABBREV_DOT = re.compile(r"\b(?:Dr|Mr|Mrs|Ms|Jr|Sr)\.\s+")


def _citation(window: str) -> str:
    """Keep the order sentence and a following start-date or prescriber sentence.

    A leading list number such as ``1.`` is not a sentence boundary, and
    ``Dr.`` is not one either.
    """

    protected = _ABBREV_DOT.sub(lambda match: match.group(0).replace(". ", ".\x00"), window.strip())
    parts = re.split(r"(?<=[A-Za-z])\. |(?<=\d{4})\. ", protected)
    kept: list[str] = []
    for index, part in enumerate(parts):
        if index == 0:
            kept.append(part)
            continue
        if re.match(r"(?:Prescriber|Start date|Ordered by|Ordering provider)\b", part, re.I):
            kept.append(part)
            continue
        break
    pieces: list[str] = []
    for part in kept:
        piece = part.replace("\x00", " ").strip().rstrip(".")
        if piece:
            pieces.append(f"{piece}.")
    return " ".join(pieces)[:300]


def _skipped(text: str) -> bool:
    if re.search(r"\bdiscontinued\b", text, re.IGNORECASE):
        return True
    if re.search(r"\bdo not restart\b", text, re.IGNORECASE):
        return True
    if re.search(r"\bnot prescribed\b", text, re.IGNORECASE):
        return True
    if re.match(r"\s*(?:stop|stopped|held|hold)\b", text, re.IGNORECASE):
        return True
    if re.search(r"\bnot filled\b", text, re.IGNORECASE):
        return True
    return False

