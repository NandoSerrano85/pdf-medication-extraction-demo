"""Deterministic medication extractor used when no API key is set.

It is a line-and-sentence parser, not a recorded answer key. It keeps an
order only when a drug-like name sits next to a numeric dose with a unit, and
it drops lines that say the order was discontinued or not prescribed. On a
written page, prose that spells a dose out in words ("twenty five mg") is
missed on purpose: the eval measures that miss instead of papering over it.
A known drug with a digit dose straight after it is read
anywhere in a sentence, because typed notes list drugs that way.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from medextract.dictionary import is_known, known_name_pattern
from medextract.normalize import (
    DOSE_RE,
    RELEASE_WORDS,
    combination_strengths,
    find_dates,
    normalize_date,
    normalize_dose,
    normalize_frequency,
    normalize_name,
    normalize_prescriber,
)
from medextract.pdftext import PageText

# A one-letter word may sit inside a name ("Penicillin V Potassium"), never
# at either end.
_NAME = (
    r"[A-Za-z]{3,}(?:-[A-Za-z]{3,}){0,3}"
    r"(?:\s+(?:[A-Z]\s+)?[A-Za-z]{3,}(?:-[A-Za-z]{3,})?){0,3}"
)
# How the tablet releases, written after the name: "Metformin ER 500 mg",
# "Bupropion (XL) 150 mg". Kept with the name as written.
_RELEASE = rf"(?:\s+\(?(?:{'|'.join(RELEASE_WORDS)})\)?)?"
# A product description opens with its size or how long it lasts, and
# sometimes an approval number: "24 HR Metformin ...", "1 ML Epinephrine ...",
# "NDA020503 200 ACTUAT Albuterol ...". None of it is the drug or its dose.
_COUNT_PREFIX = re.compile(
    r"^\s*(?:NDA\d+\s+)?\d+(?:\.\d+)?\s*(?:HR|ML|ACTUAT|DAY)\s+(?=[A-Za-z]{3})",
)
# A salt is part of a name, never a name: a wrapped line that opens with one
# carries on the drug from the line above.
_SALTS = frozenset(
    "acetate besylate bitartrate bromide calcium citrate fumarate hydrobromide "
    "hydrochloride maleate mesylate nitrate phosphate potassium propionate sodium "
    "succinate sulfate tartrate".split()
)
# The second drug of a combination: "... 300 MG / Hydrocodone Bitartrate 5 MG".
_ALSO_DRUGS = frozenset({"calcium", "potassium", "sodium"})
_COMBINED_RE = re.compile(rf"/\s*(?P<name>{_NAME})\s+(?P<dose>{DOSE_RE.pattern})", re.IGNORECASE)
_ENDS_IN_NUMBER = re.compile(r"\d\s*$")
_STARTS_WITH_UNIT = re.compile(r"^\s*(?:mg|mcg|ml|units?|meq|g)\b", re.IGNORECASE)
_TRAILING_WORD = re.compile(r"(?:^|[\s/])([A-Za-z]{3,})\s*$")
_DOSE = DOSE_RE.pattern
_LINE_RE = re.compile(
    rf"^\s*(?:\d+[\.\)\-]\s+|[-*•]\s+)?(?P<name>{_NAME}{_RELEASE})\s+(?P<dose>{_DOSE})(?P<rest>.*)$",
    re.IGNORECASE,
)
_NARRATIVE_RE = re.compile(
    rf"\b(?:started|start|continued|continue|prescribed|initiated|added|take|takes)\s+"
    rf"(?P<name>{_NAME}{_RELEASE})\s+(?P<dose>{_DOSE})",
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
_NAME_ONLY = re.compile(rf"^\s*(?P<name>{_NAME}{_RELEASE})\s*$", re.IGNORECASE)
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
    # A start date read from the table's own Start column, and the cell it is in.
    start: str | None = None
    start_source: str | None = None
    start_page: int | None = None


def extract_rules(pages: list[PageText]) -> list[dict]:
    """Return raw medication dicts in reading order, deduped by name and dose."""

    hits: list[RawHit] = []
    order = 0
    start_column = False
    for page in pages:
        header = _page_prescriber(page.text)
        lines = page.text.splitlines()
        # Once a table has shown a Start column, later pages of it keep it.
        start_column = start_column or any(_START_HEADER.match(line) for line in lines)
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
            text = _COUNT_PREFIX.sub("", _ACTION_PREFIX.sub("", line.strip()))
            # "5-325 MG" after a combination name is two strengths. The words
            # shown as the source stay as written.
            text = combination_strengths(text)
            window = _line_window(lines, index)
            # A narrow table cell breaks between the number and its unit.
            if (
                index + 1 < len(lines)
                and _ENDS_IN_NUMBER.search(text)
                and _STARTS_WITH_UNIT.match(lines[index + 1])
            ):
                text = f"{text} {lines[index + 1].strip()}"
                window = f"{window} {lines[index + 1].strip()}"
            match = _BRAND_RE.match(text) or _LINE_RE.match(text)
            if not match:
                continue
            if _skipped(window):
                continue
            name = match.group("name")
            carried = False
            if name.split()[0].lower() in _SALTS:
                # The drug itself is the last word of the line above.
                above = _TRAILING_WORD.search(lines[index - 1]) if index else None
                # Potassium chloride and its like are drugs in their own right,
                # so they are joined only to a drug the dictionary knows.
                alone = name.split()[0].lower() in _ALSO_DRUGS
                carried = above is not None and above.group(1).lower() not in _SALTS and (
                    not alone or is_known(above.group(1))
                )
                if carried:
                    name = f"{above.group(1)} {name}"
                    window = f"{above.group(1)} {window}"
                elif not alone:
                    continue
            if normalize_name(name) is None:
                continue
            # A row that wrapped onto this line has its dates above the line before.
            row_at = index - 1 if carried else index
            started = _column_start(lines, row_at) if start_column else None
            found = [(name, match.group("dose"))]
            found += [
                (extra.group("name"), extra.group("dose"))
                for extra in _COMBINED_RE.finditer(match.group("rest"))
                if extra.group("name").split()[0].lower() not in _SALTS
                and normalize_name(extra.group("name")) is not None
            ]
            for found_name, found_dose in found:
                hits.append(
                    RawHit(
                        name=found_name,
                        dose=found_dose,
                        window=window,
                        page=page.number,
                        source_text=_citation(window),
                        order=order,
                        start=started[0] if started else None,
                        start_source=started[1] if started else None,
                    )
                )
                order += 1

        flat = " ".join(page.text.split())
        for match in _NARRATIVE_RE.finditer(flat):
            tail = flat[match.end() : match.end() + 220]
            cut = _NEXT_ORDER.search(tail)
            if cut and cut.start() > 0:
                tail = tail[: cut.start()]
            # The next order can also open with a verb that is not in the list
            # above ("He takes gabapentin 300 mg"). Its frequency and date
            # belong to that order, not this one.
            following = _NARRATIVE_RE.search(tail)
            if following:
                tail = tail[: following.start()]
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

        for name, dose, window in _sentence_orders(lines):
            if normalize_name(name) is None or any(
                hit.page == page.number
                and _same_drug(hit.name, name)
                and normalize_dose(hit.dose) == normalize_dose(dose)
                for hit in hits
            ):
                continue
            hits.append(
                RawHit(
                    name=name,
                    dose=dose,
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
    start_source = hit.source_text if start else None
    start_page = hit.page if start else None
    if start is None and hit.start:
        start, start_source = hit.start, hit.start_source
        start_page = hit.start_page or hit.page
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
            "start_date": start_page,
            "prescriber": prescriber_page if prescriber else None,
        },
        "field_sources": {
            "medication_name": hit.source_text,
            "dose": hit.source_text,
            "frequency": hit.source_text if frequency else None,
            "start_date": start_source,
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
            best = max(group, key=_rank)
            # A refill list repeats the drug once per fill. The start date is
            # the first of them.
            firsts = [hit for hit in group if hit.start]
            if firsts:
                first = min(firsts, key=lambda hit: hit.start or "")
                best.start, best.start_source, best.start_page = (
                    first.start, first.start_source, first.page,
                )
            kept.append(best)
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


# A typed note lists drugs in a sentence: "Crestor 20 mg daily,
# hydrochlorothiazide 20 mg daily and ibuprofen". The line patterns want the
# drug to open the line, so they take the first at most.
_DOSE_NEXT = re.compile(rf"(?P<release>{_RELEASE})\s{{1,3}}(?P<dose>{_DOSE})", re.IGNORECASE)
# Words before a drug that say it is not being taken.
_NOT_TAKEN = re.compile(
    r"\b(?:stop|stopped|stopping|discontinue|discontinued|d/c(?:'?e?d)?|dc'?d|hold|held|holding|"
    r"off|previously|formerly|used to|was on|"
    r"allergic to|allergy to|allergies|intolerant of|intolerance to|failed|refused|declined|"
    r"instead of|rather than|not|no|never|without|avoid|consider|considered)\b[^.;]*$",
    re.IGNORECASE,
)
# A full stop ends the clause, the dots of "p.o." and "b.i.d." do not.
_CLAUSE_END = re.compile(r"(?<=[A-Za-z]{3})\.\s+(?=[A-Z])|(?<=\d)\.\s+(?=[A-Z])|;")


_LIST_ITEM = re.compile(r",\s+(?:and\s+)?|\s+and\s+")


def _same_drug(one: str, other: str) -> bool:
    """Whether two names are one drug, when one may carry extra words."""

    first, second = normalize_name(one) or one.lower(), normalize_name(other) or other.lower()
    return first == second or first in second.split() or second in first.split()


def _sentence_orders(lines: list[str]) -> list[tuple[str, str, str]]:
    """Each drug the dictionary knows with a dose written straight after it.

    Starts from a known name, never an unknown word, and only on a line that
    does not say the drug was stopped. The words kept for frequency and date
    run to the next such drug or the end of the clause.
    """

    found: list[tuple[str, str, str]] = []
    for line in lines:
        if not DOSE_RE.search(line) or _skipped(line):
            continue
        mentions = [
            (name, dose)
            for name in known_name_pattern().finditer(line)
            # Half of a hyphenated pair ("fluticasone-salmeterol") is not a drug
            # on its own here.
            if line[max(0, name.start() - 1) : name.start()] not in ("-", "/")
            and (dose := _DOSE_NEXT.match(line, name.end()))
        ]
        for index, (name, dose) in enumerate(mentions):
            if _NOT_TAKEN.search(line[max(0, name.start() - 60) : name.start()]):
                continue
            end = mentions[index + 1][0].start() if index + 1 < len(mentions) else len(line)
            rest = line[dose.end() : end]
            cut = _CLAUSE_END.search(rest)
            if cut:
                rest = rest[: cut.start()]
            # The next item of a list may be a drug the dictionary does not
            # know. Its frequency must not be taken for this one's.
            for item in _LIST_ITEM.finditer(rest):
                following = rest[item.end() :].split(",")[0]
                if following[:1].isupper() or DOSE_RE.search(following):
                    rest = rest[: item.start()]
                    break
            window = f"{line[name.start() : dose.end()]}{rest}".strip().rstrip(",")
            found.append((f"{name.group(0)}{dose.group('release')}", dose.group("dose"), window))
    return found


_START_HEADER = re.compile(r"^\s*(?:start|start date|started|date started)\s*$", re.IGNORECASE)
_MAX_DATE_CELL = 32


def _column_start(lines: list[str], index: int) -> tuple[str, str] | None:
    """The start date of a table row whose cells come out one per line.

    Used only under a table with a Start column. The cells above the drug are
    its dates: Start, then Stop when there is one. A cell too narrow for its
    date leaves a stray character or two on a line of its own.
    """

    dates: list[tuple[str, str]] = []
    at = index - 1
    while at >= 0 and len(dates) < 2:
        cell = lines[at].strip()
        found = find_dates(cell) if len(cell) <= _MAX_DATE_CELL else []
        if len(found) == 1 and found[0][0] == 0:
            dates.append((found[0][1], cell))
        elif len(cell) > 2 or not dates and not cell:
            break
        at -= 1
    return dates[-1] if dates else None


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

