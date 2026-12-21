"""How many tablets, capsules, films or patches one dose is, as a line says it.

"Take 2 tablets every 6 hours" is two; "1-2 tabs" and "one to two capsules"
are counted at the most, two; "1/2 tablet" is a half. The opioid daily total
multiplies the strength by this. A line that gives two different counts
("2 in the morning, 1 at bedtime") has no single answer and is reported as
unclear, never guessed.

Written by Claude from public prescription wordings. No pharmacist has
reviewed it.
"""

from __future__ import annotations

import re
from typing import Any

_WORDS = {
    "half": 0.5, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
}
_FORM = (
    r"(?:tab(?:let)?s?|cap(?:sule)?s?|caplets?|films?|lozenges?|troches?|patch(?:es)?|"
    r"pills?|strips?)"
)
_NUMBER = (
    rf"(?:\d+\s+\d/\d|\d+(?:\.\d+)?/\d+|\d*\.\d+|\d+|½|"
    rf"(?:{'|'.join(_WORDS)})(?:\s+and\s+(?:a|one)\s+half)?|(?:a|one)\s+half)"
)
_RANGE = rf"(?P<low>{_NUMBER})(?:\s*(?:-|–|to|or)\s*(?P<high>{_NUMBER}))?"
_VERB = r"(?:take|takes|give|place|apply|dissolve|chew|swallow|use|put|insert)"
_ROUTE = (
    r"(?:po|p\.o\.|by\s+mouth|orally|oral|sl|under\s+(?:the\s+)?tongue|"
    r"q\s*-?\s*\d|qd|bid|tid|qid|every|daily|twice|nightly)"
)
# A count with its form: "2 tablets", "one to two tabs", "1/2 a tablet".
_WITH_FORM = re.compile(
    rf"(?<![\d./-]){_RANGE}\s*(?:of\s+a\s+|a\s+|\(\w+\)\s*)?(?P<form>{_FORM})\b", re.IGNORECASE
)
# A bare count where only a count can stand: "Take 2 by mouth", "1-2 PO TID".
_BARE = re.compile(
    rf"(?:^\s*(?:sig\s*:?\s*)?(?:{_VERB}\s+)?|\b{_VERB}\s+|\b{_FORM}\s*[,;:]?\s+)"
    rf"{_RANGE}\s*(?={_ROUTE}\b)",
    re.IGNORECASE,
)
# "#30 tablets", "30 tablets dispensed", "qty 60 tabs" count the bottle, not the dose.
_SUPPLY_BEFORE = re.compile(
    r"(?:#|\b(?:qty|quantity|disp(?:ense)?d?|supply|total|of|refills?)\b\.?\s*:?)\s*$", re.I
)
_SUPPLY_AFTER = re.compile(r"^\s*(?:dispensed|total|supplied|refills?|per\s+bottle)", re.I)
# "not to exceed 8 tablets per day" is the day's cap, not a dose.
_CAP_BEFORE = re.compile(
    r"\b(?:exceed|max(?:imum)?(?:\s+daily\s+amount)?|more\s+than|no\s+more\s+than)\s*:?\s*(?:of\s+)?$",
    re.IGNORECASE,
)
_CAP_AFTER = re.compile(
    r"^\s*(?:(?:per|a|each|in|within|every)\s+(?:a\s+)?(?:day|24)|/\s*(?:day|d\b|24)|daily\b|"
    r"(?:with)?in\s+(?:a\s+)?24)",
    re.IGNORECASE,
)
# "2 tablets (10 mg)" and "2 tablets = 10 mg" give the whole dose beside the count.
_WHOLE_DOSE = re.compile(
    rf"{_FORM}\s*(?:\(|=|,?\s*(?:for\s+a\s+)?total(?:ing)?\s*(?:of\s*)?)\s*"
    r"(?P<mg>\d+(?:\.\d+)?)\s*mg\b",
    re.IGNORECASE,
)
_MG = re.compile(r"(?<![\d./-])(\d+(?:\.\d+)?)\s*mg\b", re.IGNORECASE)
_STRENGTH_BEFORE = re.compile(r"(?:mg|mcg|ml|g|%|/)\s*$", re.IGNORECASE)


def _number(text: str) -> float | None:
    text = text.strip().lower()
    if text == "½":
        return 0.5
    if text in ("a half", "one half"):
        return 0.5
    mixed = re.fullmatch(r"(\d+)\s+(\d)/(\d)", text)
    if mixed and int(mixed.group(3)):
        return int(mixed.group(1)) + int(mixed.group(2)) / int(mixed.group(3))
    fraction = re.fullmatch(r"(\d+(?:\.\d+)?)/(\d+)", text)
    if fraction:
        return float(fraction.group(1)) / int(fraction.group(2)) if int(fraction.group(2)) else None
    and_half = re.fullmatch(r"(\w+)\s+and\s+(?:a|one)\s+half", text)
    if and_half and and_half.group(1) in _WORDS:
        return _WORDS[and_half.group(1)] + 0.5
    if text in _WORDS:
        return float(_WORDS[text])
    try:
        return float(text)
    except ValueError:
        return None


def _counts(text: str) -> list[tuple[float, bool, str]]:
    found: list[tuple[float, bool, str]] = []
    taken: list[tuple[int, int]] = []
    for pattern in (_WITH_FORM, _BARE):
        for match in pattern.finditer(text):
            start = match.start("low")
            if any(begin <= start < end for begin, end in taken):
                continue
            before, after = text[:start], text[match.end() :]
            if _SUPPLY_BEFORE.search(before) or _SUPPLY_AFTER.match(after):
                continue
            if _CAP_BEFORE.search(before) or _CAP_AFTER.match(after):
                continue
            form = match.groupdict().get("form") or ""
            # "5 mg tablets" names the tablet; the 5 is its strength.
            if form and _STRENGTH_BEFORE.search(text[start : match.start("form")]):
                continue
            low = _number(match.group("low"))
            high = _number(match.group("high")) if match.group("high") else None
            if low is None or low <= 0 or low > 12 or (high is not None and high > 12):
                continue
            taken.append((start, match.end()))
            most = max(low, high) if high is not None else low
            found.append((most, high is not None and high != low, form.lower()))
    return found


def units_per_dose(line: str | None) -> dict[str, Any] | None:
    """The count one dose is made of, or None when the line gives none.

    Returns ``units`` (None when the line gives different counts), whether a
    range was counted ``at_most``, and the ``form`` word as written.
    """

    if not line:
        return None
    counts = _counts(line)
    if not counts:
        return None
    if len({units for units, _, _ in counts}) > 1:
        return {"units": None, "at_most": False, "form": counts[0][2]}
    units, _, form = counts[0]
    return {
        "units": units,
        "at_most": any(ranged for _, ranged, _ in counts),
        "form": form or next((name for _, _, name in counts if name), ""),
    }


def dose_is_whole(line: str | None, amount: float, units: float) -> bool:
    """Whether ``amount`` mg is already the whole dose, not one tablet's strength.

    True when the line states the whole dose beside the count ("2 tablets
    (10 mg)"), or states a smaller strength that the count multiplies up to
    it ("5 mg tablets, take 2" on a row whose dose reads 10 mg).
    """

    text = line or ""
    if any(abs(float(match.group("mg")) - amount) < 0.001 for match in _WHOLE_DOSE.finditer(text)):
        return True
    return any(
        abs(float(match.group(1)) * units - amount) < 0.001 and units != 1
        for match in _MG.finditer(text)
    )
