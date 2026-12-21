"""Check a packet's pages before anyone relies on them.

Three things go wrong with a claim file before any medication is read:

* **The same page arrives several times.** Most repeats are not exact copies.
  They differ by a fax header, a received stamp or a page counter, and slip
  past a byte-for-byte comparison. Here a page is a copy when its content
  lines match an earlier page once those marks are set aside. A page that
  matches except for a line with a number in it (a dose, a date) is *not* a
  copy. It is reported as "almost the same" with the lines that differ,
  because that line may be the amendment that matters.
* **A page belongs to someone else.** A page whose patient name or record
  number differs from the rest of the packet is flagged, and so is every
  medication read from it.
* **A record is mentioned but not there.** A page that points to an attached
  record (a medication administration record, a pharmacy printout) when no
  page in the packet is one, and printed page numbers with a gap.

Nothing is deleted. Every page stays in the packet and on the screen. A copy
is read once, not three times, and what is found here is evidence for a
person, with the page to look at.
"""

from __future__ import annotations

import copy
import re
from collections import Counter
from difflib import SequenceMatcher
from functools import lru_cache
from typing import Any

from medextract.checks import check_key, marked
from medextract.normalize import DOSE_RE

NOTE = (
    "Copies are read once and stay viewable. A page for another patient and a "
    "record that looks missing are for a person to check."
)

# Marks a fax machine, a mail room or a copier adds. A line is set aside only
# when it has one of these and no dose on it.
_MARK = re.compile(
    r"\bfax\b|\breceived\b|\bcop(?:y|ied)\b|\bduplicate\b|\bscanned\b|\bconfidential\b|"
    r"\bpage\s*\d+\s*(?:of|/)\s*\d+\b|\bpg\.?\s*\d+\b|\bsynthetic\b|\bintake\b|"
    r"^\s*\d{1,2}/\d{1,2}/\d{2,4}\s+\d{1,2}:\d{2}",
    re.IGNORECASE,
)
_PAGE_COUNTER = re.compile(r"\bpage\s*(\d{1,3})\s*of\s*(\d{1,3})\b", re.IGNORECASE)
_PATIENT = re.compile(
    r"^\s*(?:patient(?: name)?|member|pt|re)\s*[:\-]\s*"
    r"(?P<name>[A-Z][A-Za-z'\-]+(?:\s+[A-Z][A-Za-z'\-]+){1,2})",
    re.IGNORECASE,
)
_RECORD_ID = re.compile(
    r"\b(?:mrn|member id|claim (?:number|no\.?|#)|record number)\s*[:\-]?\s*"
    r"(?P<id>[A-Z0-9][A-Z0-9\-]{3,})",
    re.IGNORECASE,
)
_POINTS_TO = re.compile(
    r"\b(?:attached|enclosed|included|see|refer to|per the|is on the|are on the|in the)\b",
    re.IGNORECASE,
)

# A kind of record, the words a page uses to point at it, and the words that
# head a page when it is one.
_RECORDS: tuple[tuple[str, re.Pattern[str], re.Pattern[str]], ...] = (
    (
        "medication administration record",
        re.compile(r"\bmedication administration record\b|\bMAR\b"),
        re.compile(r"^\s*(?:medication administration record|MAR)\b", re.IGNORECASE),
    ),
    (
        "pharmacy fill history",
        re.compile(r"\bpharmacy (?:printout|fill history|records?)\b", re.IGNORECASE),
        re.compile(r"^\s*pharmacy (?:printout|fill history|records?)\b", re.IGNORECASE),
    ),
    (
        "medication list",
        re.compile(r"\bmedication list\b", re.IGNORECASE),
        re.compile(
            r"^\s*(?:(?:current|active|discharge) )?medication(?:s| list| orders)\b", re.IGNORECASE
        ),
    ),
    (
        "discharge summary",
        re.compile(r"\bdischarge summary\b", re.IGNORECASE),
        re.compile(r"^\s*discharge summary\b", re.IGNORECASE),
    ),
    (
        "operative report",
        re.compile(r"\boperative (?:report|note)\b", re.IGNORECASE),
        re.compile(r"^\s*operative (?:report|note)\b", re.IGNORECASE),
    ),
)

# Two lines are the same line when this much of them matches. Scanned copies
# of a typed page land above it; two different orders land well below.
_SAME_LINE = 0.9
# A page with fewer content lines than this is not compared: two nearly blank
# pages are not copies of each other in any useful sense.
_MIN_LINES = 3
# Share of a copy's lines that may fail to match, when none has a number.
_LOOSE_SHARE = 0.12
# Below this share of matching lines, two pages are simply different pages.
_NEAR_SHARE = 0.7
_MAX_SHOWN = 4


def check_pages(pages: list[tuple[int, str]]) -> dict[str, Any]:
    """Copies, almost-copies, other-patient pages and missing records.

    The answer depends on the page text alone, and one look at a case asks
    for it several times (the history, the opioid total, each opioid rule),
    so the last few answers are kept. Each caller gets its own copy.
    """

    return copy.deepcopy(_check_pages(tuple((number, text) for number, text in pages)))


@lru_cache(maxsize=16)
def _check_pages(pages: tuple[tuple[int, str], ...]) -> dict[str, Any]:
    content = {number: _content_lines(text) for number, text in pages}
    written = {number: _as_written(text) for number, text in pages}
    raw = {number: _raw(text) for number, text in pages}
    copies: list[dict[str, Any]] = []
    near: list[dict[str, Any]] = []
    copy_of: dict[int, int] = {}
    pages_text = dict(pages)
    for position, (number, _text) in enumerate(pages):
        if len(content[number]) < _MIN_LINES:
            continue
        for earlier, _earlier_text in pages[:position]:
            if earlier in copy_of or len(content[earlier]) < _MIN_LINES:
                continue
            verdict = _compare(content[earlier], content[number])
            if verdict is None:
                continue
            kind, differs = verdict
            if kind == "near":
                near.append(
                    {
                        "page": number,
                        "like": earlier,
                        "differs": [written[number].get(line, line) for line in differs][
                            :_MAX_SHOWN
                        ],
                    }
                )
                continue
            copy_of[number] = earlier
            copies.append(
                {
                    "page": number,
                    "copy_of": earlier,
                    # Exact means nothing was added on the way: no header, no stamp.
                    "exact": raw[number] == raw[earlier],
                    "added": _marks(pages[position][1], pages_text[earlier])[:_MAX_SHOWN],
                }
            )
            break
    # A page reported as a copy is not also reported as almost the same.
    near = [item for item in near if item["page"] not in copy_of]
    patient, other = _other_patient(pages)
    missing = _missing(pages, copy_of)
    groups: dict[int, list[int]] = {}
    for item in copies:
        groups.setdefault(item["copy_of"], []).append(item["page"])
    return {
        "note": NOTE,
        "page_count": len(pages),
        "unique_pages": len(pages) - len(copies),
        "patient": patient,
        "copies": copies,
        "copy_groups": [
            {"page": original, "copies": pages_} for original, pages_ in sorted(groups.items())
        ],
        "near": near,
        "other_patient": other,
        "missing": missing,
        "attention": len(near) + len(other) + len(missing),
    }


def check_packet(extraction: Any) -> dict[str, Any]:
    """The same check, for a saved extraction."""

    result = check_pages([(page.page, page.text) for page in extraction.pages])
    result["case_id"] = extraction.case_id
    return result


def packet_checks(packet: dict[str, Any]) -> list[dict[str, Any]]:
    """Every packet finding a person can settle, with its key.

    Copies are not on the list: they are read once and need no decision.
    """

    checks = [
        {
            "key": check_key("packet another patient", item["page"], item["reason"]),
            "text": item["reason"],
            "page": item["page"],
        }
        for item in packet["other_patient"]
    ]
    checks += [
        {
            "key": check_key("packet missing", item["page"], item["reason"]),
            "text": item["reason"],
            "page": item["page"],
        }
        for item in packet["missing"]
    ]
    checks += [
        {
            "key": check_key("packet almost the same", item["page"], "\n".join(item["differs"])),
            "text": f"Page {item['page']} is like page {item['like']} but not a copy.",
            "page": item["page"],
        }
        for item in packet["near"]
    ]
    return checks


def with_settled_packet(
    packet: dict[str, Any], settled: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    """The packet check with each finding marked settled or still open.

    ``attention`` becomes the number still open. Nothing is removed.
    """

    keys = iter(packet_checks(packet))
    result = {**packet}
    found = []
    for part in ("other_patient", "missing", "near"):
        result[part] = [
            {**item, "check": marked(next(keys)["key"], settled)} for item in packet[part]
        ]
        found += [item["check"] for item in result[part]]
    result["attention"] = sum(1 for check in found if not check["settled"])
    result["settled_checks"] = sum(1 for check in found if check["settled"])
    return result


def copy_pages(pages: list[tuple[int, str]]) -> dict[int, int]:
    """``{copy: original}`` for every page that only repeats an earlier one."""

    return {item["page"]: item["copy_of"] for item in check_pages(pages)["copies"]}


def _content_lines(text: str) -> list[str]:
    lines = []
    for line in text.splitlines():
        if _MARK.search(line) and not DOSE_RE.search(line):
            continue
        squeezed = re.sub(r"[^a-z0-9]+", " ", line.lower()).strip()
        if len(squeezed) >= 3:
            lines.append(squeezed)
    return lines


def _as_written(text: str) -> dict[str, str]:
    """Each content line as the page wrote it, by its compared form."""

    return {
        re.sub(r"[^a-z0-9]+", " ", line.lower()).strip(): line.strip()[:300]
        for line in text.splitlines()
    }


def _raw(text: str) -> str:
    return re.sub(r"\s+", " ", _PAGE_COUNTER.sub("", text)).strip().lower()


def _marks(copy: str, original: str) -> list[str]:
    """The header and stamp lines a copy carries that its original does not."""

    seen = {line.strip() for line in original.splitlines()}
    return [
        line.strip()[:120]
        for line in copy.splitlines()
        if line.strip()
        and line.strip() not in seen
        and _MARK.search(line)
        and not _PAGE_COUNTER.search(line)
        and "synthetic" not in line.lower()
    ]


def _compare(first: list[str], second: list[str]) -> tuple[str, list[str]] | None:
    """("copy" | "near", lines that differ), or None for different pages."""

    if first == second:
        return "copy", []
    shared = set(first) & set(second)
    if len(shared) < _NEAR_SHARE * min(len(set(first)), len(set(second))) and not _word_overlap(
        first, second
    ):
        return None
    left = _unmatched(second, first)
    right = _unmatched(first, second)
    unmatched = len(left) + len(right)
    total = len(first) + len(second)
    if unmatched == 0:
        return "copy", []
    if (total - unmatched) / total < _NEAR_SHARE:
        return None
    harmless = not any(re.search(r"\d", line) for line in (*left, *right))
    if harmless and unmatched / total <= _LOOSE_SHARE:
        return "copy", []
    return "near", left or right


def _word_overlap(first: list[str], second: list[str]) -> bool:
    """A cheap test that two pages share most words, before the slow comparison."""

    one = {word for line in first for word in line.split()}
    two = {word for line in second for word in line.split()}
    if not one or not two:
        return False
    return len(one & two) / min(len(one), len(two)) >= 0.75


def _unmatched(lines: list[str], against: list[str]) -> list[str]:
    """Lines with no counterpart on the other page, allowing for scanning errors."""

    pool = set(against)
    # Two lines can only be alike when their numbers agree, as written or
    # with the spaces removed. Sorting the other page's lines by their
    # numbers once means a line is compared with those few, not with every
    # line. A long record has thousands of lines, and comparing each with
    # each took minutes.
    by_numbers: dict[tuple[str, ...], list[str]] = {}
    by_tight: dict[tuple[str, ...], list[str]] = {}
    for other in pool:
        by_numbers.setdefault(_numbers(other), []).append(other)
        by_tight.setdefault(_tight_numbers(other), []).append(other)
    missing = []
    for line in lines:
        if line in pool:
            continue
        if any(_similar(line, other) for other in by_numbers.get(_numbers(line), ())):
            continue
        if any(_similar(line, other) for other in by_tight.get(_tight_numbers(line), ())):
            continue
        missing.append(line)
    return missing


@lru_cache(maxsize=65536)
def _numbers(line: str) -> tuple[str, ...]:
    return tuple(re.findall(r"\d+", line))


@lru_cache(maxsize=65536)
def _tight_numbers(line: str) -> tuple[str, ...]:
    return tuple(re.findall(r"\d+", line.replace(" ", "")))


@lru_cache(maxsize=131072)
def _similar(one: str, two: str) -> bool:
    if abs(len(one) - len(two)) > 0.2 * max(len(one), len(two)):
        return False
    # A different number is a different line, however alike the words are:
    # "tramadol 50 mg" against "tramadol 100 mg" is the case that matters.
    if _numbers(one) != _numbers(two):
        return _digits_misread(one, two)
    return SequenceMatcher(None, one, two, autojunk=False).ratio() >= _SAME_LINE


def _digits_misread(one: str, two: str) -> bool:
    """Scanners split and join digits ("2 025"). Compare with the spaces removed."""

    if _tight_numbers(one) != _tight_numbers(two):
        return False
    tight_one, tight_two = one.replace(" ", ""), two.replace(" ", "")
    return SequenceMatcher(None, tight_one, tight_two, autojunk=False).ratio() >= _SAME_LINE


def _page_patient(text: str) -> tuple[str | None, str | None]:
    name = None
    record = None
    for line in text.splitlines():
        if name is None:
            match = _PATIENT.match(line)
            if match:
                name = " ".join(match.group("name").split()[:2])
        if record is None:
            match = _RECORD_ID.search(line)
            if match and re.search(r"\d", match.group("id")):
                record = match.group("id").upper()
    return name, record


def _same_person(one: str, two: str) -> bool:
    return SequenceMatcher(None, one.lower(), two.lower()).ratio() >= 0.8


def _other_patient(pages: list[tuple[int, str]]) -> tuple[str | None, list[dict[str, Any]]]:
    found = {number: _page_patient(text) for number, text in pages}
    names = Counter(name for name, _record in found.values() if name)
    if not names:
        return None, []
    # The most common name is the packet's patient. The first page breaks a tie.
    patient = max(names, key=lambda name: (names[name], -_first_page(found, name)))
    records = Counter(
        record for name, record in found.values() if record and name and _same_person(name, patient)
    )
    flagged = []
    for number, (name, record) in found.items():
        if name and not _same_person(name, patient):
            flagged.append(
                {
                    "page": number,
                    "name": name,
                    "record_number": record,
                    "reason": f"This page is for {name}. The rest of the packet is for {patient}.",
                }
            )
        elif record and records and record not in records and not name:
            flagged.append(
                {
                    "page": number,
                    "name": None,
                    "record_number": record,
                    "reason": (
                        f"This page has record number {record}. The rest of the packet has "
                        f"{max(records, key=records.get)}."
                    ),
                }
            )
    return patient, flagged


def _first_page(found: dict[int, tuple[str | None, str | None]], name: str) -> int:
    return min(number for number, (seen, _record) in found.items() if seen == name)


def _missing(pages: list[tuple[int, str]], copy_of: dict[int, int]) -> list[dict[str, Any]]:
    missing: list[dict[str, Any]] = []
    for label, points, heads in _RECORDS:
        present = any(
            heads.match(line) for _number, text in pages for line in text.splitlines()[:12]
        )
        if present:
            continue
        for number, text in pages:
            if number in copy_of:
                continue
            line = next(
                (
                    sentence
                    for sentence in re.split(r"(?<=[.;])\s+", " ".join(text.split()))
                    if points.search(sentence) and _POINTS_TO.search(sentence)
                ),
                None,
            )
            if line:
                missing.append(
                    {
                        "kind": "record",
                        "page": number,
                        "source_text": line[:300],
                        "reason": (
                            f"Page {number} refers to a {label}, but no page in this packet "
                            "looks like one. It may not have been sent."
                        ),
                    }
                )
                break
    missing.extend(_counter_gaps(pages))
    return missing


def _counter_gaps(pages: list[tuple[int, str]]) -> list[dict[str, Any]]:
    """Printed "Page 3 of 5" numbers that skip a page, within one run of pages."""

    gaps: list[dict[str, Any]] = []
    run: list[tuple[int, int]] = []
    total = 0

    def close() -> None:
        if not run or total <= 0:
            return
        seen = {printed for _number, printed in run}
        absent = [value for value in range(1, total + 1) if value not in seen]
        if absent and len(absent) < total:
            listed = ", ".join(str(value) for value in absent)
            gaps.append(
                {
                    "kind": "pages",
                    "page": run[0][0],
                    "source_text": "",
                    "reason": (
                        f"The pages are numbered 1 to {total}, but printed page {listed} "
                        f"{'is' if len(absent) == 1 else 'are'} not in the packet."
                    ),
                }
            )

    for number, text in pages:
        match = _PAGE_COUNTER.search(text)
        if not match:
            continue
        printed, of = int(match.group(1)), int(match.group(2))
        if run and (of != total or printed <= run[-1][1]):
            close()
            run = []
        total = of
        run.append((number, printed))
    close()
    return gaps
