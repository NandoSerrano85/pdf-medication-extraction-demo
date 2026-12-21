"""The drug name guard: a second look at names read from handwriting or dictation.

A misread drug name is the costly mistake. "Hydralazine" and "hydroxyzine",
"tramadol" and "trazodone" differ by a few strokes or sounds. The guard does
not decide which one was meant. It puts what a careful reader would check
beside the name, at the moment a person reviews it:

* the listed names that look or sound closest to what was read,
* whether the dose that was read is a usual one for each of them,
* a plain warning when the dose does not fit the name that was read but
  does fit a similar one, or when the name is not on the list at all.

The dose ranges are in ``config/drug_doses.yaml``. They are illustrative
and wide. A warning is a reason to look again, never a finding.
"""

from __future__ import annotations

import difflib
import re
from functools import lru_cache
from typing import Any

import yaml

from medextract.dictionary import drug_names
from medextract.models import Extraction, Medication
from medextract.paths import config_dir

NOTE = (
    "A second look at names read from handwriting or heard in a recording. "
    "The dose ranges are illustrative. A warning means look again, not that anything is wrong."
)
SOURCES = {"handwriting": "handwriting", "voice": "voice note"}
# How alike two names must be to be offered, and to be called a near twin.
_OFFER = 0.62
_TWIN = 0.72
_DOSE = re.compile(r"^(\d+(?:\.\d+)?)(?:/\d+(?:\.\d+)?)*\s*(mcg|mg|g)$", re.IGNORECASE)
_TO_MG = {"mcg": 0.001, "mg": 1.0, "g": 1000.0}
_SOUNDS = (
    ("ph", "f"), ("ck", "k"), ("qu", "kw"), ("x", "ks"), ("c", "k"), ("q", "k"),
    ("z", "s"), ("y", "i"), ("th", "t"),
)


@lru_cache(maxsize=1)
def dose_ranges() -> dict[str, tuple[float, float]]:
    path = config_dir() / "drug_doses.yaml"
    if not path.is_file():
        return {}
    table = (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("usual_single_dose_mg")
    return {str(name).lower(): (float(low), float(high)) for name, (low, high) in table.items()}


def sound_key(name: str) -> str:
    """A rough spelling of how a name sounds, so "sertralene" meets "sertraline"."""

    text = name.lower()
    for written, said in _SOUNDS:
        text = text.replace(written, said)
    text = re.sub(r"[^a-z]", "", text)
    head, tail = text[:1], re.sub(r"[aeiou]+", "a", text[1:])
    return re.sub(r"(.)\1+", r"\1", head + tail)


def likeness(read: str, listed: str) -> float:
    """How alike two names look or sound, from 0 to 1."""

    read, listed = read.lower(), listed.lower()
    looks = difflib.SequenceMatcher(None, read, listed).ratio()
    sounds = difflib.SequenceMatcher(None, sound_key(read), sound_key(listed)).ratio()
    return round(max(looks, sounds - 0.05), 3)


def dose_in_mg(dose: str | None) -> float | None:
    match = _DOSE.match((dose or "").strip())
    if not match:
        return None
    return float(match.group(1)) * _TO_MG[match.group(2).lower()]


def dose_fit(name: str, dose: str | None) -> str:
    """"fits", "outside" or "unknown" for one name and the dose that was read."""

    amount, limits = dose_in_mg(dose), dose_ranges().get(name.lower())
    if amount is None or limits is None:
        return "unknown"
    return "fits" if limits[0] <= amount <= limits[1] else "outside"


def _range_words(name: str) -> str:
    low, high = dose_ranges()[name]
    return f"{low:g} to {high:g} mg"


def _either(names: list[str], joiner: str = "or") -> str:
    return f" {joiner} ".join(names[:2])


def check_name(read: str, dose: str | None) -> dict[str, Any]:
    """The guard's view of one name and the dose read with it."""

    name = read.strip().lower()
    listed = name in drug_names()
    ranked = sorted(
        ((likeness(name, other), other) for other in drug_names() if other != name),
        reverse=True,
    )
    own = dose_fit(name, dose) if listed else "unknown"
    # A listed name is only compared with its near twins. A name that is not
    # listed is probably misspelled, so it is compared more widely, but only
    # with names about as close as the closest one.
    floor = _TWIN if listed else _OFFER
    best = ranked[0][0] if ranked else 0.0
    candidates = [
        {"name": other, "likeness": score, "dose": dose_fit(other, dose)}
        for score, other in ranked
        if score >= floor and score >= best - 0.15
    ]
    # A name the dose rules out goes last, and only three are shown.
    candidates.sort(key=lambda item: (item["dose"] == "outside", -item["likeness"]))
    candidates = candidates[:3]
    possible = [item["name"] for item in candidates if item["dose"] != "outside"]
    fitting = [item["name"] for item in candidates if item["dose"] == "fits"]
    ruled_out = [item["name"] for item in candidates if item["dose"] == "outside"]
    shown = read.strip()
    if not listed:
        if possible:
            level = "warn"
            message = f"'{shown}' is not on the drug list. It may be {_either(possible)}."
        elif candidates:
            level = "warn"
            message = (
                f"'{shown}' is not on the drug list. It looks like {_either(ruled_out)}, "
                f"but {dose} is not a usual dose of that. Check the name and the dose."
            )
        else:
            level = "look"
            message = f"'{shown}' is not on the drug list, so its spelling could not be checked."
    elif own == "outside" and fitting:
        level = "warn"
        message = (
            f"{dose} is not a usual dose of {name} ({_range_words(name)}), but it is a usual "
            f"dose of {fitting[0]}, which is a similar name. Check which drug was meant."
        )
    elif own == "outside":
        level = "warn"
        message = (
            f"{dose} is not a usual dose of {name} ({_range_words(name)}). "
            "Check the name and the dose."
        )
    elif possible:
        level = "look"
        message = (
            f"A similar name is on the list: {_either(possible, 'and')}. "
            f"Make sure this is {name}."
        )
    else:
        level = "ok"
        if own == "fits":
            message = f"{dose} is a usual dose of {name}."
        elif dose_in_mg(dose) is None:
            message = f"No dose in mg was read, so {name} could not be checked against one."
        else:
            message = f"No dose range on file for {name}."
        if ruled_out:
            message += f" The similar names ({', '.join(ruled_out)}) do not fit this dose."
    return {
        "read": read.strip(),
        "on_list": listed,
        "dose": dose,
        "dose_fit": own,
        "level": level,
        "message": message,
        "candidates": candidates,
    }


def _source(extraction: Extraction, medication: Medication) -> str | None:
    kinds = {page.page: page.kind for page in extraction.pages}
    kind = kinds.get(medication.source_page or medication.medication_name.page or 0)
    return kind if kind in SOURCES else None


def name_guard(extraction: Extraction) -> dict[str, Any]:
    """One check per medication read from handwriting or a voice note."""

    checks = []
    for medication in extraction.medications:
        source = _source(extraction, medication)
        cell = medication.medication_name
        read = cell.normalized or cell.raw
        if source is None or not read or cell.human_status == "rejected":
            continue
        dose = medication.dose.normalized or medication.dose.raw
        checks.append(
            {
                "medication_id": medication.id,
                "page": medication.source_page,
                "source": SOURCES[source],
                # A person has already confirmed or typed this name.
                "settled": cell.human_status in {"approved", "edited"},
                **check_name(read, dose),
            }
        )
    return {
        "case_id": extraction.case_id,
        "note": NOTE,
        "checks": checks,
        "attention": sum(
            1 for check in checks if check["level"] == "warn" and not check["settled"]
        ),
    }
