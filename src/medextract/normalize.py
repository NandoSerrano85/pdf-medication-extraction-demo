"""Normalize doses, frequencies, dates, names, and prescriber strings.

Dates use US month/day order when the input is numeric. The map is small and
explicit on purpose: it is a demo normalizer, not a medication knowledge base.
"""

from __future__ import annotations

import re
from datetime import date

# Whole-string aliases only. Applied after lowercasing and punctuation cleanup.
NAME_ALIASES = {
    "hctz": "hydrochlorothiazide",
    "hct": "hydrochlorothiazide",
    "asa": "aspirin",
    "apap": "acetaminophen",
    # A few brand names, for a brand written with no generic beside it.
    "tylenol": "acetaminophen",
    "lipitor": "atorvastatin",
    "zoloft": "sertraline",
    "coumadin": "warfarin",
    "eliquis": "apixaban",
    "lasix": "furosemide",
    "glucophage": "metformin",
}

# Tokens that mean the span is not a drug name.
NAME_STOP = {
    "stop",
    "start",
    "date",
    "page",
    "patient",
    "prescriber",
    "doctor",
    "continue",
    "continued",
    "started",
    "synthetic",
    "fictional",
    "please",
    "current",
    "medication",
    "medications",
    "dose",
    "sig",
    "take",
    "taking",
    "remains",
    "course",
    "hold",
    "note",
    "notes",
    "fax",
    "from",
    "scan",
    "scanned",
    "copy",
    "addendum",
    "outside",
    "demo",
    "clinic",
    "record",
    "assessment",
    "plan",
    "history",
    "allergies",
    "allergy",
    "none",
    "ordering",
    "provider",
    "request",
    "treatment",
}

_UNIT = (
    r"milligrams|milligram|micrograms|microgram|mg|mcg|μg|µg|ug|"
    r"meq|iu|units|unit|ml|milliliters|milliliter|grams|gram|g"
)
# Possessive quantifiers and the lookbehind keep matching linear. Without them
# a long digit run (a typo, an account number) backtracks for minutes.
_NUM = r"(?<!\d)\d++(?:\.\d++)?(?:\s*/\s*\d++(?:\.\d++)?)?"
DOSE_RE = re.compile(rf"(?P<num>{_NUM})\s*(?P<unit>{_UNIT})\b", re.IGNORECASE)

_UNIT_CANON = {
    "mg": "mg",
    "milligram": "mg",
    "milligrams": "mg",
    "mcg": "mcg",
    "μg": "mcg",
    "µg": "mcg",
    "ug": "mcg",
    "microgram": "mcg",
    "micrograms": "mcg",
    "g": "g",
    "gram": "g",
    "grams": "g",
    "ml": "mL",
    "milliliter": "mL",
    "milliliters": "mL",
    "unit": "units",
    "units": "units",
    "iu": "IU",
    "meq": "mEq",
}

_MONTH = (
    r"jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|"
    r"dec(?:ember)?"
)
_ISO_RE = re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b")
_MDY_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
_MDY_NAMED_RE = re.compile(
    rf"\b({_MONTH})\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b",
    re.IGNORECASE,
)
_DMY_NAMED_RE = re.compile(
    rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({_MONTH})\s+(\d{{4}})\b",
    re.IGNORECASE,
)

_MONTH_INDEX = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}

_LABELED_PRESCRIBER = re.compile(
    r"\b(?:Prescriber|Ordered by|Ordering provider|Attending|Provider)\s*[:\-]\s*"
    r"(Dr\.?\s+[A-Za-z]+(?:\s+[A-Za-z]+){1,2})",
    re.IGNORECASE,
)
_ANY_PRESCRIBER = re.compile(
    r"\b(Dr\.?\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,2})\b"
)


def _format_number(raw: str) -> str:
    parts = re.split(r"\s*/\s*", raw.strip())
    formatted: list[str] = []
    for part in parts:
        number = float(part)
        if number.is_integer():
            formatted.append(str(int(number)))
        else:
            formatted.append(f"{number:.4f}".rstrip("0").rstrip("."))
    return "/".join(formatted)


def normalize_dose(text: str | None) -> str | None:
    if not text or not str(text).strip():
        return None
    match = DOSE_RE.search(str(text))
    if not match:
        return None
    unit = _UNIT_CANON.get(match.group("unit").lower())
    if unit is None:
        return None
    return f"{_format_number(match.group('num'))} {unit}"


def normalize_frequency(text: str | None) -> str | None:
    if not text or not str(text).strip():
        return None
    raw = str(text).lower()
    raw = (
        raw.replace("b.i.d.", " bid ")
        .replace("t.i.d.", " tid ")
        .replace("q.i.d.", " qid ")
        .replace("q.d.", " qd ")
        .replace("q.h.s.", " qhs ")
    )
    prn = bool(re.search(r"\b(prn|as needed|as-needed|if needed)\b", raw))
    base: str | None = None
    interval = re.search(
        r"\b(?:every|q)\s*(\d{1,2})\s*(?:hours|hour|hrs|hr|h)\b",
        raw,
    )
    if interval:
        base = f"every {int(interval.group(1))} hours"
    elif re.search(
        r"\b(bid|twice daily|twice a day|two times (?:a day|daily)|"
        r"2 times (?:a day|daily))\b",
        raw,
    ):
        base = "twice daily"
    elif re.search(
        r"\b(tid|three times daily|three times a day|3 times (?:a day|daily))\b",
        raw,
    ):
        base = "three times daily"
    elif re.search(r"\b(qid|four times daily|four times a day)\b", raw):
        base = "four times daily"
    elif re.search(r"\b(qhs|at bedtime|every night|nightly|every bedtime)\b", raw):
        base = "at bedtime"
    elif re.search(
        r"\b(qd|qam|once daily|once a day|every day|every morning|in the morning|daily)\b",
        raw,
    ):
        base = "once daily"
    elif re.search(r"\bweekly\b", raw):
        base = "weekly"
    if base and prn:
        return f"{base} as needed"
    if base:
        return base
    if prn:
        return "as needed"
    return None


def _month_number(token: str) -> int | None:
    lowered = token.lower()
    if lowered.startswith("sept"):
        lowered = "sep"
    return _MONTH_INDEX.get(lowered[:3])


def _iso(year: int, month: int, day: int) -> str | None:
    if year < 1900 or year > 2100:
        return None
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def find_dates(text: str) -> list[tuple[int, str]]:
    """Return ``(start_index, ISO date)`` for every date in ``text``."""

    found: list[tuple[int, str]] = []
    for match in _ISO_RE.finditer(text):
        iso = _iso(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        if iso:
            found.append((match.start(), iso))
    for match in _MDY_NAMED_RE.finditer(text):
        month = _month_number(match.group(1))
        if month is None:
            continue
        iso = _iso(int(match.group(3)), month, int(match.group(2)))
        if iso:
            found.append((match.start(), iso))
    for match in _DMY_NAMED_RE.finditer(text):
        month = _month_number(match.group(2))
        if month is None:
            continue
        iso = _iso(int(match.group(3)), month, int(match.group(1)))
        if iso:
            found.append((match.start(), iso))
    for match in _MDY_RE.finditer(text):
        iso = _iso(int(match.group(3)), int(match.group(1)), int(match.group(2)))
        if iso:
            found.append((match.start(), iso))
    return found


def normalize_date(text: str | None) -> str | None:
    """Pick one date. A date introduced as a start date beats other dates."""

    if not text or not str(text).strip():
        return None
    found = find_dates(str(text))
    if not found:
        return None

    def rank(item: tuple[int, str]) -> tuple[int, int]:
        pos, _iso_value = item
        window = str(text)[max(0, pos - 48) : pos].lower()
        # The closer cue wins, so a start date later on the same line
        # is not discarded just because a date of birth sits further left.
        start_at = window.rfind("start")
        dob_at = max(window.rfind("dob"), window.rfind("birth"))
        if start_at >= 0 and start_at >= dob_at:
            priority = 2
        elif dob_at >= 0:
            priority = 0
        else:
            priority = 1
        return (priority, -pos)

    found.sort(key=rank, reverse=True)
    return found[0][1]


def normalize_name(text: str | None) -> str | None:
    if not text or not str(text).strip():
        return None
    cleaned = str(text).strip().lower().replace("–", "-").replace("—", "-")
    cleaned = re.sub(r"[^\w\s\-]", "", cleaned)
    cleaned = re.sub(r"[\s_]+", " ", cleaned).strip(" -")
    if not cleaned:
        return None
    cleaned = NAME_ALIASES.get(cleaned, cleaned)
    tokens = cleaned.split()
    if any(token in NAME_STOP for token in tokens):
        return None
    if len(cleaned) < 3:
        return None
    return cleaned


def _tidy_person(name: str) -> str:
    parts = name.replace(",", " ").split()
    if parts and parts[0].lower().rstrip(".") == "dr":
        parts = parts[1:]
    pretty: list[str] = []
    for part in parts:
        if part.isupper() or part.islower():
            pretty.append(part[:1].upper() + part[1:].lower())
        else:
            pretty.append(part)
    if len(pretty) < 2:
        return ""
    return "Dr. " + " ".join(pretty)


def normalize_prescriber(text: str | None) -> str | None:
    if not text or not str(text).strip():
        return None
    labeled = _LABELED_PRESCRIBER.search(str(text))
    if labeled:
        tidy = _tidy_person(labeled.group(1))
        return tidy or None
    generic = _ANY_PRESCRIBER.search(str(text))
    if generic:
        tidy = _tidy_person(generic.group(1))
        return tidy or None
    return None


def normalize_field(field: str, raw: str | None) -> str | None:
    if field == "medication_name":
        return normalize_name(raw)
    if field == "dose":
        return normalize_dose(raw)
    if field == "frequency":
        return normalize_frequency(raw)
    if field == "start_date":
        return normalize_date(raw)
    if field == "prescriber":
        return normalize_prescriber(raw)
    return None
