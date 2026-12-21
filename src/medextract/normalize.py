"""Normalize doses, frequencies, dates, names, and prescriber strings.

A numeric date is read month first (the US habit) unless the document itself
shows it writes dates day first: see ``date_order``. The map is small and
explicit on purpose: it is a demo normalizer, not a medication knowledge base.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date

from medextract.dictionary import dictionary, generic_for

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
    # "less than 5 mg", "approximately 20 mL", "the 40 mg dose": seen as rows
    # in typed reports.
    "less",
    "than",
    "approximately",
    "the",
}

_UNIT = (
    r"milligrams|milligram|micrograms|microgram|mg|mcg|μg|µg|ug|"
    r"meq|iu|units|unit|ml|milliliters|milliliter|grams|gram|g"
)
# Possessive quantifiers and the lookbehind keep matching linear. Without them
# a long digit run (a typo, an account number) backtracks for minutes.
_NUM = r"(?<!\d)\d++(?:\.\d++)?(?:\s*/\s*\d++(?:\.\d++)?){0,3}"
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
# The day may run straight into a time: 2013-12-16T15:10:09-05:00.
_ISO_RE = re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})(?:\b|(?=T\d))")
# A numeric date with slashes or dots: 01/15/2024, 15/01/2024, 15.01.2024.
# Which number is the month is decided in ``find_dates``.
_MDY_RE = re.compile(r"(?<![\d./])(\d{1,2})([/.])(\d{1,2})\2(\d{4})(?![\d/]|\.\d)")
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


# A microgram sign that did not survive a copy arrives as "?" or the
# replacement character: "20?g". No other dose unit has a letter that can be
# lost this way, so it is read as micrograms.
_LOST_MICRO = re.compile(r"(?<=\d)\s?[?\ufffd]g\b")
# A two-drug product gives both strengths: "250 per 50 microgram".
_PER_STRENGTH = re.compile(
    rf"(?<![\d.])(\d+(?:\.\d+)?)\s+per\s+(\d+(?:\.\d+)?)(?=\s*(?:{_UNIT})\b)", re.IGNORECASE
)
_MASS_UNITS = frozenset({"mg", "mcg", "g"})
# How close a strength must follow a volume to be the dose: "0.64ml 6mg",
# "5 mL (250 mg)".
_MASS_AFTER_VOLUME = 4


# A combination product gives one strength per ingredient with hyphens
# between: "HYDROCODONE-ACETAMINOPHEN 5-325 MG", "NORCO 10-325 MG".
_COMBINATION = re.compile(
    r"(?<![A-Za-z\-/])(?P<name>[A-Za-z]{3,}(?:[-/][A-Za-z]{3,}){0,3})(?P<gap>\s+)"
    r"(?P<strengths>\d+(?:\.\d+)?(?:-\d+(?:\.\d+)?){1,3})(?=\s*(?:mg|mcg)\b)",
    re.IGNORECASE,
)


def combination_strengths(text: str) -> str:
    """The same line with a combination product's strengths joined by slashes.

    "5-325 MG" becomes "5/325 MG" only when the name before it has as many
    ingredients as there are numbers: a hyphenated name, or a brand the
    dictionary lists with that many. "Lorazepam 1-2 mg" is a range and is
    left as it is.
    """

    def joined(match: re.Match[str]) -> str:
        name = match.group("name").lower()
        parts = re.split(r"[-/]", name)
        if len(parts) == 1:
            parts = list(dictionary().brands.get(name, ()))
        strengths = match.group("strengths").split("-")
        if len(parts) < 2 or len(parts) != len(strengths):
            return match.group(0)
        return f"{match.group('name')}{match.group('gap')}{'/'.join(strengths)}"

    return _COMBINATION.sub(joined, text)


def tidy_dose_text(text: str) -> str:
    """The same words with a damaged microgram sign and "X per Y" made readable."""

    return _PER_STRENGTH.sub(r"\1/\2", _LOST_MICRO.sub(" mcg", text))


def normalize_dose(text: str | None) -> str | None:
    if not text or not str(text).strip():
        return None
    text = tidy_dose_text(str(text))
    match = DOSE_RE.search(text)
    if not match:
        return None
    if _UNIT_CANON.get(match.group("unit").lower()) == "mL":
        # A volume with its strength written straight after it: the strength
        # is the dose, the volume is how it comes.
        after = DOSE_RE.search(text, match.end())
        if (
            after
            and after.start() - match.end() <= _MASS_AFTER_VOLUME
            and _UNIT_CANON.get(after.group("unit").lower()) in _MASS_UNITS
        ):
            match = after
    unit = _UNIT_CANON.get(match.group("unit").lower())
    if unit is None:
        return None
    return f"{_format_number(match.group('num'))} {unit}"


# The European way to write a schedule: tablets at morning-noon-night, with
# an optional fourth slot for bedtime. Not a date and not a phone number.
_SLOTS = re.compile(r"(?<![\d/.\-])[0-3](?:-[0-3]){2,3}(?![\d/.\-])")
_TIMES_A_DAY = {
    1: "once daily",
    2: "twice daily",
    3: "three times daily",
    4: "four times daily",
    5: "five times daily",
    6: "six times daily",
}
# A count of hours written as a word: "every six hours", "every four to six hours".
_HOUR_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "eight": 8, "ten": 10, "twelve": 12,
}  # fmt: skip
_SPELLED_HOURS = re.compile(
    rf"\b(every|to|-)\s*({'|'.join(_HOUR_WORDS)})\b(?=\s*(?:to\b|-|hours?\b|hrs?\b))"
)
# Two counts a day with a range between them: "2-3 times a day", "BID-TID".
_TIMES_SPAN = re.compile(
    r"(?<![\d.])([1-6])\s*(?:-|to)\s*([1-6])\s*(?:x|times)\s*(?:/|a|per)?\s*(?:day|daily)\b"
)
_SHORT_COUNT = {"qd": 1, "bid": 2, "tid": 3, "qid": 4}
_SHORT_SPAN = re.compile(r"\b(qd|bid|tid|qid)\s*(?:-|to|/)\s*(bid|tid|qid)\b")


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
        .replace("p.r.n.", " prn ")
    )
    raw = _SPELLED_HOURS.sub(lambda m: f"{m.group(1)} {_HOUR_WORDS[m.group(2)]}", raw)
    prn = bool(re.search(r"\b(prn|as needed|as-needed|if needed|when needed)\b", raw))
    base: str | None = None
    interval = re.search(
        r"\b(?:every|q)\.?\s*(\d{1,2})\s*(?:hours|hour|hrs|hr|h)\b",
        raw,
    )
    # "2x/day", "3 x a day", "4x daily": seen in clinic shorthand.
    times = re.search(r"(?<![\d\-])([1-6])\s*x\s*(?:/|a|per)?\s*(?:day|daily)\b", raw)
    span = re.search(
        r"\b(?:every|q)[.\-]?\s*(\d{1,2})\s*(?:-|to)\s*(\d{1,2})\s*(?:hours|hour|hrs|hr|h)\b", raw
    )
    counts = _TIMES_SPAN.search(raw)
    short = _SHORT_SPAN.search(raw)
    if short:
        counts = None
        low, high = _SHORT_COUNT[short.group(1)], _SHORT_COUNT[short.group(2)]
    elif counts:
        low, high = int(counts.group(1)), int(counts.group(2))
    if (counts or short) and low < high:
        # "2-3 times a day" is a range, not three times a day. It is kept as
        # a range; the opioid total counts it at the most it allows.
        base = f"{low} to {high} times daily"
    elif re.search(r"\d\s*(?:-|to)\s*\d\s*(?:x|times)\b", raw):
        # A range with no "a day" after it. Left for a person.
        return "as needed" if prn else None
    elif span:
        base = f"every {int(span.group(1))} to {int(span.group(2))} hours"
    elif interval:
        base = f"every {int(interval.group(1))} hours"
    elif times:
        base = _TIMES_A_DAY[int(times.group(1))]
    elif re.search(
        r"\b(bid|twice daily|twice (?:a|per) day|two times (?:(?:a|per) day|daily)|"
        r"2 times (?:(?:a|per) day|daily))\b",
        raw,
    ):
        base = "twice daily"
    elif re.search(
        r"\b(tid|three times daily|three times (?:a|per) day|3 times (?:(?:a|per) day|daily))\b",
        raw,
    ):
        base = "three times daily"
    elif re.search(
        r"\b(qid|four times daily|four times (?:a|per) day|4 times (?:(?:a|per) day|daily))\b",
        raw,
    ):
        base = "four times daily"
    elif re.search(r"\b(?:5|five) times (?:(?:a|per) day|daily)\b", raw):
        base = "five times daily"
    elif re.search(r"\b(?:6|six) times (?:(?:a|per) day|daily)\b", raw):
        base = "six times daily"
    elif re.search(r"\b(biw|twice (?:a|per) week|twice weekly|2\s*x\s*(?:/|a|per)?\s*week)\b", raw):
        base = "twice weekly"
    elif re.search(r"\d\s*(?:x|times)\b", raw):
        # "6x daily" or "2-3 times a day": a count this reader has no standard
        # wording for. Saying "once daily" because the word "daily" is there
        # would be wrong, so it is left for a person.
        return None
    elif re.search(
        r"\b(qhs|q\s?hs|hs|at bedtime|at night|every night|nightly|every bedtime)\b", raw
    ):
        base = "at bedtime"
    elif re.search(
        r"\b(qd|q\s?am|q\s?pm|qday|every evening|in (?:the )?(?:morning|evening)|"
        r"once daily|once (?:a|per) day|every day|every morning|daily)\b",
        raw,
    ):
        base = "once daily"
    elif re.search(
        r"\b(weekly|qw|q\s?wk|every week|every 1 weeks?|once (?:a|per) week|1\s?/\s?(?:week|wk))\b",
        raw,
    ):
        base = "weekly"
    elif every := re.search(r"\b(?:every|q)\s*(\d{1,2})\s*(day|week|month)s?\b", raw):
        count, span = int(every.group(1)), every.group(2)
        if count == 1:
            base = {"day": "once daily", "week": "weekly", "month": "monthly"}[span]
        elif count > 1:
            base = f"every {count} {span}s"
    elif re.search(r"\b(every other day|qod)\b", raw):
        base = "every other day"
    elif re.search(r"\b(every other week)\b", raw):
        base = "every 2 weeks"
    elif re.search(r"\b(monthly|every month|once (?:a|per) month)\b", raw):
        base = "monthly"
    elif slots := _SLOTS.search(raw):
        # "1-0-0": how many at morning, noon and night. Two tablets in one
        # slot is still one time a day.
        base = _TIMES_A_DAY.get(sum(part != "0" for part in slots.group(0).split("-")))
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


_DATE_ORDER: ContextVar[str] = ContextVar("medextract_date_order", default="month_first")


def date_order(texts: Iterable[str]) -> str:
    """How a document writes numeric dates: month_first, day_first or mixed.

    Only a date that can be read one way counts as a sign: 15/01/2024 is day
    first, 01/15/2024 is month first. A document with no such date is taken
    as month first, the US habit this tool started with. One with both kinds
    is mixed, and is also read month first.
    """

    day = month = 0
    for text in texts:
        for match in _MDY_RE.finditer(text):
            first, second = int(match.group(1)), int(match.group(3))
            if first > 12 >= second:
                day += 1
            elif second > 12 >= first:
                month += 1
    if day and month:
        return "mixed"
    return "day_first" if day else "month_first"


@contextmanager
def reading_dates_of(texts: Iterable[str]) -> Iterator[str]:
    """Read numeric dates the way this document writes them.

    Inside the block ``find_dates`` and ``normalize_date`` take 03/04/2025 as
    3 April when the document is day first. Yields the order that was found.
    """

    order = date_order(texts)
    token = _DATE_ORDER.set("day_first" if order == "day_first" else "month_first")
    try:
        yield order
    finally:
        _DATE_ORDER.reset(token)


def either_order_readings(text: str | None) -> set[str]:
    """Both readings of every numeric date in the text whose day and month
    could be swapped: 03/04/2025 gives 2025-03-04 and 2025-04-03."""

    readings: set[str] = set()
    for match in _MDY_RE.finditer(text or ""):
        first, second, year = int(match.group(1)), int(match.group(3)), int(match.group(4))
        if first != second and first <= 12 and second <= 12:
            readings.update(
                iso for iso in (_iso(year, first, second), _iso(year, second, first)) if iso
            )
    return readings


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
    day_first = _DATE_ORDER.get() == "day_first"
    for match in _MDY_RE.finditer(text):
        first, second, year = int(match.group(1)), int(match.group(3)), int(match.group(4))
        # 15/01/2024 can only be day first, whatever the rest of the document
        # does. 03/04/2025 follows the document, and is month first (US) when
        # the document gives no sign.
        if first > 12 >= second or (day_first and not second > 12 >= first):
            iso = _iso(year, second, first)
        else:
            iso = _iso(year, first, second)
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


RELEASE_WORDS = ("er", "xr", "xl", "sr", "dr", "la", "cr", "cd", "xt", "ec", "ir", "odt")
_RELEASE_END = re.compile(rf"\s+(?:{'|'.join(RELEASE_WORDS)})$")


def drug_of(name: str) -> str:
    """The drug a normalized name is, without how it releases.

    "metformin er" is metformin when a rule asks which drug a row is. The
    name on the row keeps the "er".
    """

    bare = _RELEASE_END.sub("", name).strip()
    return (NAME_ALIASES.get(bare) or generic_for(bare) or bare) if bare else name


def normalize_name(text: str | None) -> str | None:
    if not text or not str(text).strip():
        return None
    cleaned = str(text).strip().lower().replace("–", "-").replace("—", "-")
    cleaned = re.sub(r"[^\w\s\-]", "", cleaned)
    cleaned = re.sub(r"[\s_]+", " ", cleaned).strip(" -")
    if not cleaned:
        return None
    cleaned = NAME_ALIASES.get(cleaned) or generic_for(cleaned) or cleaned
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
