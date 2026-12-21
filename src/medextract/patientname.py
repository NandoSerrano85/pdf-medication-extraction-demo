"""Find the patient's name in a packet, and say when a person should check it.

A packet can name its patient many ways: a labeled line ("Patient: Marisol
Reyes", "Pt: Reyes, Marisol", "RE: Mr. Colin O'Bara"), a label in the middle
of a header line ("DOB 1/2/1960  Patient Name: ..."), a title ("Patient
Record: ..."), a label with the name on the next line, a scan that read the
label wrong ("Pat1ent: ..."), or a sentence in a recording ("The patient is
Colin O'Bara"). This module reads every one of those, on every page, and
keeps where each was read.

Nothing is guessed. The name shown is one that is written or said in the
packet. When that name is unclear, the reading says why and lists the other
names a person could choose:

* it was heard in a recording or read from handwriting,
* the packet writes it more than one way,
* it was read with characters that are not letters, or is only one word,
* it is close to, but not the same as, a patient already on file.

A person's choice is kept on the review copy (``Extraction.patient_decision``)
and wins everywhere the name is used. See ``medextract.review.decide_patient``.
"""

from __future__ import annotations

import difflib
import re
from typing import Any

from medextract.models import Extraction
from medextract.nameguard import likeness

_MAX_NAME = 80
# Two names this alike (0 to 1) may be the same person spelled two ways.
ALIKE = 0.78
_MAX_OPTIONS = 6

# Labels that can only mean the patient, longest first.
_STRONG = (
    "name of patient", "patient's name", "patient’s name", "patient name", "patient record",
    "injured worker", "member name", "employee name", "claimant name", "pt name",
    "patient", "claimant", "member", "pt",
)
# Labels that often name the patient but can name someone else. The value
# must look like a full name.
_WEAK = ("full name", "regarding", "name", "re")
_SEPARATOR = r"\s*(?:[:\-–—|]\s*|\t\s*|\s{2,})"


def _labels(names: tuple[str, ...]) -> str:
    return "|".join(re.escape(name) for name in sorted(names, key=len, reverse=True))


_AT_START = re.compile(
    rf"^\W*(?P<label>{_labels(_STRONG + _WEAK)}){_SEPARATOR}(?P<value>\S.*)$", re.IGNORECASE
)
# In the middle of a line only a colon or a bar counts, so "patient-reported"
# and "the patient is stable" are not labels.
_IN_LINE = re.compile(
    rf"(?<![A-Za-z])(?P<label>{_labels(_STRONG[:9] + ('patient', 'claimant'))})"
    r"\s*[:|]\s*(?P<value>\S.*)$",
    re.IGNORECASE,
)
_LABEL_ALONE = re.compile(rf"^\W*(?:{_labels(_STRONG[:10])})\s*:?\s*$", re.IGNORECASE)
# A scan or handwriting can misread the label itself.
_NOISY_LABEL = re.compile(
    r"^\W*(?P<label>[A-Za-z01|!]{5,9})(?:\s+[Nn]a[mn]e)?\s*[:\-]\s*(?P<value>\S.*)$"
)
_NOT_PATIENT_LABEL = frozenset(
    "parent payment patent partner patients patience pattern".split()
)

# Where the name stops: at the next label, a date, an age, or a column gap.
_NEXT_LABEL = re.compile(
    r"[.,;]?\s+(?:mrn|member id|claim (?:number|no\.?|#)|dob|d\.o\.b\.?|date of birth|born|"
    r"record number|record no\.?|sex|gender|age|aged|date|phone|tel|address|acct|account|"
    r"id|ssn|visit|encounter|provider|prescriber|physician|doctor|dr|insurer|insurance|"
    r"m|f|male|female)\b\.?\s*(?:[:#\-]|\d|$).*$",
    re.IGNORECASE,
)
_CUT = re.compile(r"\s*(?:\(|\[|\||\t|\s{3,}|\s[#\d]|\s[-–—]\s).*$")
_TITLE = re.compile(r"^(?:mr|mrs|ms|miss|mx|master)\b\.?\s+", re.IGNORECASE)
_SUFFIX = r"(?:jr|sr|ii|iii|iv)\.?"
# A generator's made-up names carry digits ("Abbie917 Adams676").
_MADE_UP_DIGITS = re.compile(r"(?<=[A-Za-z]{2})\d+\b")
_WORD = re.compile(r"[A-Za-z][A-Za-z'’\-]*\.?")
_PARTICLES = frozenset("de del della der di da dos du la le van von bin ibn al el st".split())
_NOT_A_NAME = frozenset(
    "a an the this that here not no none nil unknown unnamed today doctor dr patient patients "
    "name record records information info see attached above below provided given listed "
    "stable alert doing new n/a na tbd pending same id number date page synthetic fictional "
    "reported confirmed states denies may will has is was are for of and or to on with "
    "medication medications history summary note notes clinic hospital pharmacy insurance "
    "authorization request referral".split()
)

# A dictation says who it is about in a sentence, with no label. Read on
# recorded pages only, and only a name said with capitals.
_SAID = r"(?P<value>(?:(?:Mr|Mrs|Ms|Miss)\.?\s+)?[A-Z][A-Za-z'’\-]+(?:\s+[A-Z][A-Za-z'’\-]+){0,2})"
_SPOKEN = (
    re.compile(rf"\b[Pp]atient(?:'s|’s)? name is {_SAID}"),
    re.compile(rf"\b[Pp]atient is {_SAID}"),
    re.compile(
        rf"\b(?i:note|dictation|visit|follow-up|follow up|update)\s+(?:for|on|regarding|about)\s+"
        rf"(?:(?:the|my)\s+)?(?:patient,?\s+)?{_SAID}"
    ),
    re.compile(rf"\b(?:[Ss]eeing|[Ss]aw|[Ss]een) {_SAID} (?:today|in clinic|for)\b"),
    re.compile(
        r"(?P<value>(?:Mr|Mrs|Ms|Miss)\.?\s+[A-Z][A-Za-z'’\-]+(?:\s+[A-Z][A-Za-z'’\-]+)?)"
        r",? (?:is here|is in|is a|is an|comes in|came in|presents|returns|was seen)\b"
    ),
)

# How much a mention counts toward being the packet's patient.
_WEIGHT = {"text": 4.0, "ocr": 3.0, "handwriting": 2.0, "voice": 1.0}
_HOW_READ = {
    "text": "written on page {page}",
    "ocr": "read from the scan on page {page}",
    "handwriting": "read from handwriting on page {page}",
    "voice": "as heard in the recording",
}


def name_key(name: str | None) -> str | None:
    """One key for a written name, whatever its case or spacing."""

    if not name:
        return None
    return " ".join(re.sub(r"[^a-z' \-]", " ", name.lower().replace("’", "'")).split()) or None


def _squash(name: str) -> str:
    return re.sub(r"[^a-z]", "", name.lower())


def alike(one: str, two: str) -> float:
    """How alike two names look or sound, with their spaces taken out, so
    "Colinobara" meets "Colin O'Bara" and "Marisol Ray" meets "Marisol Reyes"."""

    first, second = _squash(one), _squash(two)
    if not first or not second:
        return 0.0
    if first == second:
        return 1.0
    return likeness(first, second)


def tidy_name(value: str, *, kind: str = "text", spoken: bool = False) -> str | None:
    """The name inside a value read after a label, or None when there is none.

    "REYES, MARISOL A.   DOB: 3/4/1961" gives "Marisol A. Reyes".
    """

    value = " ".join(value.replace("\u00a0", " ").split(" ")).strip()
    if kind == "text":
        value = _MADE_UP_DIGITS.sub("", value)
    value = _NEXT_LABEL.sub("", value)
    value = _CUT.sub("", value)
    value = " ".join(value.split()).strip(" .,;:'’\"-")
    if spoken:
        value = re.sub(r"(?:'s|’s)$", "", value)
    value = _TITLE.sub("", value)
    if value.count(",") == 1:
        last, first = (part.strip() for part in value.split(","))
        if re.fullmatch(_SUFFIX, first, re.IGNORECASE):
            value = f"{last} {first}"
        elif first and last:
            value = f"{first} {last}"
    elif "," in value:
        value = value.split(",")[0]
    value = value.strip(" .,;:'’\"-")
    if not value or len(value) > _MAX_NAME:
        return None
    letters = sum(char.isalpha() for char in value)
    # Capitals only ("REYES, MARISOL") is a name in a form's style. Small
    # letters only is left alone: it is ordinary words far more often than a
    # name ("Patient: tolerating well").
    if letters >= 3 and value.isupper():
        value = " ".join(_capital(word) for word in value.split())
    return value


def _capital(word: str) -> str:
    if word.lower() in _PARTICLES:
        return word.lower()
    return re.sub(
        r"[A-Za-z]+", lambda match: match.group(0)[:1].upper() + match.group(0)[1:].lower(), word
    )


def looks_like_name(value: str, *, full: bool = False, allow_odd: bool = False) -> bool:
    """Whether a tidied value can be a person's name.

    ``full`` asks for at least two words. ``allow_odd`` lets through a word
    with a digit or symbol in it, as a scan can read one.
    """

    words = value.split()
    if not 1 <= len(words) <= 5 or (full and len(words) < 2):
        return False
    if sum(char.isalpha() for char in value) < 2:
        return False
    for word in words:
        bare = word.lower().strip(".")
        if len(bare) == 1 and word[:1].isupper() and len(words) > 1:
            continue  # an initial
        if bare in _NOT_A_NAME:
            return False
        if not _WORD.fullmatch(word):
            if not (allow_odd and re.fullmatch(r"[A-Za-z][\w'’\-!|]*\.?", word)):
                return False
    first = words[0]
    if not first[:1].isupper():
        return False
    # Every word is capitalised, an initial, or a particle such as "de".
    return all(
        word[:1].isupper() or word.lower() in _PARTICLES for word in words
    )


def _is_odd(value: str) -> bool:
    return any(not _WORD.fullmatch(word) for word in value.split())


def find_mentions(extraction: Extraction) -> list[dict[str, Any]]:
    """Every place the packet names its patient, in page order."""

    mentions: list[dict[str, Any]] = []
    for page in extraction.pages:
        lines = page.text.splitlines()
        seen: set[str] = set()
        for position, line in enumerate(lines):
            for found in _line_mentions(line, lines, position, page.kind):
                key = name_key(found["value"])
                if not key or key in seen:
                    continue
                seen.add(key)
                mentions.append(
                    {
                        **found,
                        "key": key,
                        "page": page.page,
                        "kind": page.kind,
                        "source_text": found.get("source_text") or line.strip()[:300],
                    }
                )
    return mentions


def _line_mentions(
    line: str, lines: list[str], position: int, kind: str
) -> list[dict[str, Any]]:
    scanned = kind in ("ocr", "handwriting")
    if kind == "voice":
        for pattern in _SPOKEN:
            match = pattern.search(line)
            if not match:
                continue
            value = tidy_name(match.group("value"), kind=kind, spoken=True)
            if value and looks_like_name(value):
                return [{"value": value, "strong": True, "spoken": True}]
        # A transcript can still carry a written-style label ("Patient: ...").
    match = _AT_START.match(line)
    if match:
        strong = match.group("label").lower() not in _WEAK
        found = _named(match.group("value"), kind, strong=strong, scanned=scanned)
        if found:
            return [found]
        if strong:
            # "Patient:" with something that is not a name after it.
            return []
    match = _IN_LINE.search(line)
    if match:
        found = _named(match.group("value"), kind, strong=True, scanned=scanned)
        if found:
            return [found]
    if _LABEL_ALONE.match(line):
        # The name is on the line under its label, as in a form.
        for below in lines[position + 1 : position + 3]:
            if not below.strip():
                continue
            found = _named(below, kind, strong=True, scanned=scanned, full=True)
            if found:
                return [{**found, "source_text": f"{line.strip()} {below.strip()}"[:300]}]
            break
    if scanned:
        match = _NOISY_LABEL.match(line)
        if match and _reads_as_patient(match.group("label")):
            found = _named(match.group("value"), kind, strong=True, scanned=True)
            if found:
                return [{**found, "noisy_label": True}]
    return []


def _named(
    raw: str, kind: str, *, strong: bool, scanned: bool, full: bool = False
) -> dict[str, Any] | None:
    value = tidy_name(raw, kind=kind)
    if not value:
        return None
    if not looks_like_name(value, full=full or not strong, allow_odd=scanned):
        return None
    return {"value": value, "strong": strong, "spoken": False}


def _reads_as_patient(label: str) -> bool:
    word = label.lower().translate(str.maketrans("01|!", "olii"))
    if word in ("patient", "pt") or word in _NOT_PATIENT_LABEL:
        return False  # the exact label was already tried
    return difflib.SequenceMatcher(None, word, "patient").ratio() >= 0.72


def read_patient(extraction: Extraction) -> dict[str, Any]:
    """The packet's patient name as read, why it may be unclear, and the
    other names the packet offers.

    ``name`` is None when the packet names nobody. ``reasons`` is empty when
    the name is clear. ``others`` are different spellings in the same packet.
    """

    mentions = find_mentions(extraction)
    if not mentions:
        return {"name": None, "reasons": [], "others": [], "mentions": 0}
    groups: dict[str, dict[str, Any]] = {}
    for mention in mentions:
        group = groups.setdefault(
            mention["key"], {"first": mention, "score": 0.0, "pages": set(), "best": 0.0}
        )
        weight = _WEIGHT[mention["kind"]] * (1.0 if mention["strong"] else 0.5)
        if _is_odd(mention["value"]):
            weight *= 0.5
        if mention["page"] not in group["pages"]:
            group["pages"].add(mention["page"])
            group["score"] += weight
        if weight > group["best"]:
            # Show the group by its most trusted mention, so a typed page
            # wins over the same name on a handwritten one.
            group["best"], group["first"] = weight, mention
    ranked = sorted(groups.values(), key=lambda item: (-item["score"], item["first"]["page"]))
    chosen = ranked[0]["first"]
    name = _cited(chosen, pages=len(ranked[0]["pages"]))
    reasons: list[str] = []
    if chosen["kind"] == "voice" or chosen["spoken"]:
        reasons.append("It was heard in a recording, so the spelling is a guess.")
    elif chosen["kind"] == "handwriting":
        reasons.append("It was read from handwriting.")
    if _is_odd(chosen["value"]):
        reasons.append("It was read with characters that are not letters.")
    if len(chosen["value"].split()) < 2:
        reasons.append("Only one name is written, not a first and last name.")
    others = []
    chosen_words = set(chosen["key"].split())
    for group in ranked[1:]:
        other = group["first"]
        if set(other["key"].split()) <= chosen_words:
            continue  # part of the same name, such as the surname alone
        close = alike(other["value"], chosen["value"]) >= ALIKE
        others.append({**_cited(other, pages=len(group["pages"])), "alike": close})
        if close:
            where = (
                "in the recording" if other["kind"] == "voice" else f"on page {other['page']}"
            )
            reasons.append(f"The packet also has it as {other['value']} {where}.")
    return {"name": name, "reasons": reasons, "others": others, "mentions": len(mentions)}


def _cited(mention: dict[str, Any], *, pages: int) -> dict[str, Any]:
    cited = {
        "value": mention["value"],
        "page": mention["page"],
        "source_text": mention["source_text"],
        "how": _HOW_READ[mention["kind"]].format(page=mention["page"]),
        "kind": mention["kind"],
        "pages": pages,
    }
    if mention["spoken"]:
        # Kept from the first version of spoken names: the strip said so.
        cited["spoken"] = True
    return cited


def _digits(value: str | None) -> str:
    return re.sub(r"\D", "", value or "")


def contradicts(one: dict[str, Any], two: dict[str, Any]) -> bool:
    """Two packets that cannot be the same person: both give a date of birth
    or a record number, and they differ."""

    births = _digits(one.get("date_of_birth")), _digits(two.get("date_of_birth"))
    if all(births) and births[0] != births[1]:
        return True
    records = (
        _squash_id(one.get("record_number")),
        _squash_id(two.get("record_number")),
    )
    return bool(all(records) and records[0] != records[1])


def _squash_id(value: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", (value or "").lower())


def patients_on_file(summaries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One entry per patient name across the packets' list lines.

    ``summaries`` are ``{"case_id", "patient": {...}}``. A name a person has
    chosen and a name only read both count; the entry says which.
    """

    found: dict[str, dict[str, Any]] = {}
    for summary in summaries:
        patient = summary.get("patient") or {}
        key = patient.get("key")
        if not key or not patient.get("name"):
            continue
        entry = found.setdefault(
            key,
            {
                "key": key,
                "name": patient["name"],
                "date_of_birth": None,
                "record_number": None,
                "case_ids": [],
                "decided": False,
                "unclear": True,
            },
        )
        entry["case_ids"].append(summary["case_id"])
        entry["date_of_birth"] = entry["date_of_birth"] or patient.get("date_of_birth")
        entry["record_number"] = entry["record_number"] or patient.get("record_number")
        entry["decided"] = entry["decided"] or bool(patient.get("decided"))
        # One clear or decided packet is enough to trust the spelling.
        if patient.get("decided") or not patient.get("check"):
            entry["unclear"] = False
    return list(found.values())


def close_on_file(
    name: str | None,
    patient: dict[str, Any],
    on_file: list[dict[str, Any]],
    *,
    case_id: str,
    limit: int = 3,
) -> list[dict[str, Any]]:
    """Patients on other packets whose name is close to this one, or who have
    this packet's record number, best first. The same name is not listed:
    it already is that patient."""

    own_key = name_key(name)
    own_record = _squash_id(patient.get("record_number"))
    wanted = _squash(name or "")
    matcher = difflib.SequenceMatcher(None, "", wanted) if wanted else None
    close: list[tuple[float, dict[str, Any]]] = []
    for entry in on_file:
        if entry["key"] == own_key:
            continue
        elsewhere = [other for other in entry["case_ids"] if other != case_id]
        if not elsewhere:
            continue
        same_record = bool(own_record) and own_record == _squash_id(entry["record_number"])
        score = 0.0
        if matcher is not None:
            theirs = _squash(entry["name"])
            if abs(len(theirs) - len(wanted)) <= 5:
                matcher.set_seq1(theirs)
                # The cheap bounds rule most names out before the full compare.
                floor = ALIKE - 0.2
                if matcher.real_quick_ratio() >= floor and matcher.quick_ratio() >= floor:
                    score = alike(name or "", entry["name"])
        if same_record:
            score = max(score, 0.99)
        elif score < ALIKE or contradicts(patient, entry):
            continue
        close.append(
            (
                score,
                {
                    "value": entry["name"],
                    "packets": len(elsewhere),
                    "date_of_birth": entry["date_of_birth"],
                    "record_number": entry["record_number"],
                    "same_record": same_record,
                    "decided": entry["decided"],
                    "unclear": entry["unclear"],
                },
            )
        )
    close.sort(
        key=lambda item: (-item[0], item[1]["unclear"], -item[1]["packets"], item[1]["value"])
    )
    return [entry for _score, entry in close[:limit]]


def clean_typed_name(value: str | None) -> str:
    """A name a person typed, tidied. Raises ValueError with words for the
    screen when it cannot be a name."""

    name = " ".join((value or "").split()).strip(" ,;:")
    if not name:
        raise ValueError("Type the patient's name.")
    if len(name) > _MAX_NAME:
        raise ValueError(f"A name can be up to {_MAX_NAME} characters.")
    if not re.fullmatch(r"[^\W\d_](?:[^\W\d_]|[ .,'’\-])*", name):
        raise ValueError(
            "A name can have letters, spaces, hyphens, apostrophes and periods only."
        )
    if sum(char.isalpha() for char in name) < 2:
        raise ValueError("Type the patient's full name.")
    return name


def patient_view(
    extraction: Extraction,
    *,
    patient: dict[str, Any] | None = None,
    on_file: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """What the screen shows about the patient's name: the name in use, how
    it stands, why it needs a look, and the names a person can pick.

    ``status`` is ``decided`` (a person chose it), ``check`` (unclear),
    ``missing`` (nothing read) or ``clear``.
    """

    reading = read_patient(extraction)
    decision = extraction.patient_decision
    read = reading["name"]
    patient = patient or {}
    close = close_on_file(
        read["value"] if read else None, patient, on_file or [], case_id=extraction.case_id
    )
    reasons = list(reading["reasons"])
    for entry in close:
        if entry["same_record"]:
            reasons.append(
                f"Another packet with the same record number is for {entry['value']}."
            )
        else:
            reasons.append(f"It is close to {entry['value']}, a patient on another packet.")

    options: list[dict[str, Any]] = []

    def offer(value: str, note: str, **more: Any) -> None:
        if name_key(value) in {name_key(option["value"]) for option in options}:
            return
        options.append({"value": value, "note": note, **more})

    if read:
        offer(read["value"], _sentence(read["how"]), page=read["page"],
              source_text=read["source_text"], source="read")
    for entry in close:
        note = f"On {entry['packets']} other packet" + ("" if entry["packets"] == 1 else "s")
        if entry["same_record"]:
            note += ", same record number"
        elif entry["date_of_birth"]:
            note += f", born {entry['date_of_birth']}"
        offer(entry["value"], note, source="on_file")
    for other in reading["others"]:
        offer(other["value"], _sentence(other["how"]), page=other["page"],
              source_text=other["source_text"], source="packet")
    if decision is not None:
        status = "decided"
    elif not read:
        status = "missing"
    elif reasons:
        status = "check"
    else:
        status = "clear"
    return {
        "status": status,
        "name": decision.name if decision is not None else (read["value"] if read else None),
        "read": read,
        "reasons": reasons,
        "options": options[:_MAX_OPTIONS],
        "decision": decision.model_dump(mode="json") if decision is not None else None,
    }


def _sentence(text: str) -> str:
    return text[:1].upper() + text[1:]


def patient_name_fact(extraction: Extraction) -> dict[str, Any] | None:
    """The patient's name as the rest of the app uses it: the name a person
    chose when there is one, otherwise the name read from the packet.

    Keeps the page and line the name was read from. A name a person typed for
    a packet that names nobody has no page.
    """

    return name_fact(read_patient(extraction), extraction)


def name_fact(reading: dict[str, Any], extraction: Extraction) -> dict[str, Any] | None:
    read = reading["name"]
    decision = extraction.patient_decision
    if decision is None:
        if not read:
            return None
        fact = {key: read[key] for key in ("value", "page", "source_text", "how")}
        if read.get("spoken"):
            fact["spoken"] = True
        return fact
    same = bool(read) and name_key(read["value"]) == name_key(decision.name)
    return {
        "value": decision.name,
        "page": read["page"] if read else None,
        "source_text": read["source_text"] if read else "",
        "how": "confirmed by a person" if same else "corrected by a person",
        "decided": True,
        "read": read["value"] if read else None,
    }
