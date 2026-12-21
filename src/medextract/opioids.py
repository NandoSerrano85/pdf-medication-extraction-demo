"""Opioid and sedative safety: daily morphine equivalents, overlap, duration.

This is arithmetic on values the product already extracts, laid out so a
reviewer can see every step:

* **Total per day.** Each opioid's dose, times doses per day, times the CDC
  conversion factor for that drug, added up as morphine milligram
  equivalents (MME). An as-needed order is counted at the most it allows,
  and says so.
* **Overlap.** Any opioid on the same case as a sedative.
* **Duration.** Days from the earliest opioid start in the packet to the
  latest dated page.
* **Over time.** From the medication history: the total at each change, and
  the highest it reached.

The factors and thresholds live in ``config/clinical_rules.yaml`` (rules
MED-006 to MED-008) with their sources. They are public reference points,
not a payer's policy, and no clinician has signed them off. An order that
cannot be counted (no frequency, a unit the factor does not cover) is listed
as not counted. It is never guessed at, so a total may be lower than the
truth, and the screen says when that is so.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from medextract.checks import check_key, marked
from medextract.clinical import doses_per_day, is_range, load_rules
from medextract.dictionary import dictionary
from medextract.models import Extraction, Medication
from medextract.normalize import combination_strengths, drug_of
from medextract.perdose import dose_is_whole, units_per_dose

NOTE = (
    "Reference arithmetic on synthetic records, using public CDC factors. It is "
    "evidence for a reviewer, not a dosing tool and not a decision."
)
_DOSE = re.compile(r"^(\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)*)\s*([A-Za-zµ]+)$")
_PART = re.compile(r"[\s\-/]+")


def opioid_rules(book: dict[str, Any] | None = None) -> dict[str, Any]:
    """The opioid settings from the rule book, in one place."""

    book = book or load_rules()
    by_type = {rule["type"]: rule for rule in book["rules"]}
    total = by_type.get("opioid_daily_total") or {}
    sedative_classes = (by_type.get("opioid_with_sedative") or {}).get("sedatives") or []
    return {
        # A name in ``no_factor`` is an opioid with no factor: its value is the
        # reason it is left out of the total.
        "factors": {
            **{str(k).lower(): str(v) for k, v in (total.get("no_factor") or {}).items()},
            **{str(k).lower(): float(v) for k, v in (total.get("factors") or {}).items()},
        },
        "caution_at": float(total.get("caution_at", 50)),
        "high_above": float(total.get("high_above", 90)),
        "sedatives": {
            name: class_name
            for class_name in sedative_classes
            for name in book["classes"].get(class_name, set())
        },
        "days": int((by_type.get("opioid_duration") or {}).get("days", 90)),
    }


def opioid_in(name: str, factors: dict[str, Any]) -> str | None:
    """The opioid a name contains: "hydrocodone-acetaminophen" -> "hydrocodone"."""

    found = _opioid_part(name, factors)
    return found[0] if found else None


def _ingredients(name: str) -> list[str]:
    """The ingredients a name stands for, in the order their strengths are written.

    "acetaminophen-codeine" is two, and so is a brand the dictionary lists
    as a pair ("norco"). Anything else is one.
    """

    lowered = name.strip().lower()
    listed = dictionary().brands.get(lowered)
    if listed and len(listed) > 1:
        return list(listed)
    return [part for part in re.split(r"\s*[-/]\s*", lowered) if part]


def _opioid_part(name: str, factors: dict[str, Any]) -> tuple[str, int, int] | None:
    """The opioid in a name, which ingredient it is, and how many there are."""

    parts = _ingredients(name)
    for index, part in enumerate(parts):
        for word in part.split():
            if word in factors:
                return word, index, len(parts)
    return None


def _own_strength(numbers: list[str], index: int, parts: int) -> float:
    """The opioid's own strength: the 60 of "acetaminophen-codeine 300/60 mg"."""

    return float(numbers[index] if len(numbers) == parts else numbers[0])


def sedative_in(name: str, sedatives: dict[str, str]) -> str | None:
    for part in _PART.split(" ".join(_ingredients(name))):
        if part in sedatives:
            return part
    return None


# "10 mg/5 mL", "20 mg per mL", "7.5/325 mg per 15 mL": mg of the first
# ingredient in so many mL.
_STRENGTH = re.compile(
    r"(?<![\d.])(?P<mg>\d+(?:\.\d+)?(?:\s*/\s*\d+(?:\.\d+)?)*)\s*mg\s*(?:/|per)\s*"
    r"(?P<ml>\d+(?:\.\d+)?)?\s*ml\b",
    re.IGNORECASE,
)
_VOLUME = re.compile(r"(?<![\d./])(?P<ml>\d+(?:\.\d+)?)\s*ml\b", re.IGNORECASE)


def liquid_strength(line: str | None, part: int = 0, parts: int = 1) -> dict[str, Any] | None:
    """The strength of a liquid and the volume taken, as one order line gives them.

    Returns ``mg`` in ``per_ml`` mL, and ``volume`` (mL per dose) when the
    line states exactly one, otherwise None. Returns None when the line has
    no strength per mL at all. ``part`` of ``parts`` picks the ingredient in
    a combination: codeine is the second of "120/12 mg per 5 mL".
    """

    text = combination_strengths(line or "")
    strength = _STRENGTH.search(text)
    if not strength:
        return None
    rest = text[: strength.start()] + " " * (strength.end() - strength.start())
    rest += text[strength.end() :]
    volumes = {float(match.group("ml")) for match in _VOLUME.finditer(rest)}
    return {
        "mg": _own_strength(re.split(r"\s*/\s*", strength.group("mg")), part, parts),
        "per_ml": float(strength.group("ml") or 1),
        "volume": volumes.pop() if len(volumes) == 1 else None,
    }


def daily_mme(
    name: str,
    dose: str | None,
    frequency: str | None,
    factors: dict[str, Any],
    line: str | None = None,
) -> dict[str, Any]:
    """One order as morphine equivalents a day, or the reason it cannot be counted.

    ``line`` is the order as written. With it a liquid is worked out from its
    strength and the volume taken, never from the strength alone.
    """

    found = _opioid_part(name, factors)
    if found is None:
        return {"mme": None, "reason": "not an opioid with a conversion factor"}
    opioid, part, parts = found
    factor = factors[opioid]
    if isinstance(factor, str):
        return {"mme": None, "reason": factor}
    match = _DOSE.match((dose or "").strip())
    liquid = liquid_strength(line, part, parts)
    if not match and liquid is None:
        return {"mme": None, "reason": "no dose that can be read as a number"}
    amount, unit = 0.0, "ml"
    if match:
        amount = _own_strength(match.group(1).split("/"), part, parts)
        unit = match.group(2).lower()
    shown = f"{amount:g} mg"
    count = units_per_dose(line) if match and (liquid is None or opioid == "fentanyl") else None
    units, units_most, units_note = 1.0, False, ""
    if count is not None and count["units"] is None:
        units_note = " (the line gives more than one count per dose, counted as one)"
    elif count is not None and count["units"] != 1 and not dose_is_whole(
        line, amount, count["units"]
    ):
        units, units_most = count["units"], count["at_most"]
        name_of = count["form"] or "a dose"
        shown = (
            f"{units:g} {name_of} of {amount:g} {unit}"
            f"{' (the most the line allows)' if units_most else ''} = {amount * units:g} {unit}"
        )
        amount = round(amount * units, 3)
    if liquid is not None and opioid != "fentanyl":
        if liquid["volume"] is None:
            return {
                "mme": None,
                "reason": (
                    f"a liquid of {liquid['mg']:g} mg in {liquid['per_ml']:g} mL, and the "
                    "line does not give one clear volume per dose"
                ),
            }
        amount = round(liquid["volume"] * liquid["mg"] / liquid["per_ml"], 3)
        unit = "mg"
        shown = (
            f"{liquid['volume']:g} mL at {liquid['mg']:g} mg in {liquid['per_ml']:g} mL "
            f"= {amount:g} mg"
        )
    if opioid == "fentanyl":
        if unit != "mcg":
            return {"mme": None, "reason": "fentanyl is only counted as a patch in mcg an hour"}
        # The patch factor already covers the whole day.
        return {
            "mme": round(amount * factor, 1),
            "per_day": None,
            "factor": factor,
            "as_needed": False,
            "at_most": units_most,
            "per_dose": units,
            "per_dose_unclear": bool(units_note),
            "working": (
                f"{shown if units != 1 else f'{amount:g} mcg'} an hour{units_note} x {factor:g}"
            ),
        }
    if unit == "ml":
        return {
            "mme": None,
            "reason": "a dose in ml needs the strength (mg per mL), which the line does not give",
        }
    if unit != "mg":
        return {"mme": None, "reason": f"a dose in {unit} cannot be converted"}
    per_day = doses_per_day(frequency)
    if per_day is None:
        return {"mme": None, "reason": "no frequency, so doses per day are unknown"}
    as_needed = bool(frequency and frequency.endswith("as needed"))
    at_most = is_range(frequency)
    shown += units_note
    return {
        "mme": round(amount * per_day * factor, 1),
        "per_day": per_day,
        "factor": factor,
        "as_needed": as_needed,
        "at_most": at_most or units_most,
        "per_dose": units,
        "per_dose_unclear": bool(units_note),
        "working": (
            f"{shown} x {per_day:g} a day{' (the most the range allows)' if at_most else ''}"
            f" x {factor:g}"
        ),
    }


def opioid_view(extraction: Extraction, history: dict[str, Any] | None = None) -> dict[str, Any]:
    """Everything the opioid and sedative section shows for one case."""

    from medextract.history import build_history

    settings = opioid_rules()
    history = history if history is not None else build_history(extraction)
    timelines = {drug["name"]: drug for drug in history["drugs"]}
    lines, uncounted = _current_lines(extraction, timelines, settings["factors"])
    sedatives = _sedatives(extraction, timelines, settings["sedatives"])
    total = round(sum(line["mme"] for line in lines), 1)
    steps = _over_time(timelines, settings["factors"])
    peak = max(steps, key=lambda step: step["total_mme"], default=None)
    duration = _duration(extraction, timelines, settings)
    applies = bool(lines or uncounted or steps)
    return {
        "case_id": extraction.case_id,
        "note": NOTE,
        "applies": applies,
        "caution_at": settings["caution_at"],
        "high_above": settings["high_above"],
        "total_mme": total,
        "level": _level(total, settings),
        "as_needed_counted": any(line["as_needed"] for line in lines),
        "range_counted": any(line.get("at_most") for line in lines),
        "lines": lines,
        "uncounted": uncounted,
        "sedatives": sedatives if applies else [],
        "overlap": bool(applies and sedatives and (lines or uncounted)),
        "duration": duration,
        "over_time": steps,
        "peak": peak if peak and peak["total_mme"] > total else None,
    }


def _regimen(item: dict[str, Any]) -> str:
    return " ".join(
        part for part in (item["medication_name"], item["dose"], item["frequency"]) if part
    )


def opioid_checks(view: dict[str, Any]) -> list[dict[str, Any]]:
    """Every opioid and sedative finding a person can settle, with its key.

    Each has a ``part`` (total, uncounted, sedative or duration) and, where
    it is about one order, that order's ``medication_id``.
    """

    if not view["applies"]:
        return []
    checks: list[dict[str, Any]] = []
    if view["level"] != "below":
        mark = view["high_above"] if view["level"] == "high" else view["caution_at"]
        words = "above the high-dose mark of" if view["level"] == "high" else "at or above"
        text = f"Opioid total {view['total_mme']:g} a day, {words} {mark:g}"
        orders = "; ".join(_regimen(line) for line in view["lines"])
        checks.append(
            {
                "part": "total",
                "medication_id": None,
                "key": check_key("opioid total", None, f"{text}|{orders}"),
                "text": text,
                "page": None,
            }
        )
    for item in view["uncounted"]:
        text = f"{_regimen(item)} not counted: {item['reason']}"
        checks.append(
            {
                "part": "uncounted",
                "medication_id": item["medication_id"],
                "key": check_key("opioid not counted", item["page"], text),
                "text": text,
                "page": item["page"],
            }
        )
    if view["overlap"]:
        opioids = ", ".join(
            sorted(line["medication_name"] for line in [*view["lines"], *view["uncounted"]])
        )
        for item in view["sedatives"]:
            text = f"{_regimen(item)} ({item['kind']}) on the same case as an opioid ({opioids})"
            checks.append(
                {
                    "part": "sedative",
                    "medication_id": item["medication_id"],
                    "key": check_key("opioid with sedative", item["page"], text),
                    "text": text,
                    "page": item["page"],
                }
            )
    duration = view["duration"]
    if duration and duration["over"]:
        text = (
            f"Opioid use runs {duration['days']} days, "
            f"{duration['first_date']} to {duration['last_date']}"
        )
        checks.append(
            {
                "part": "duration",
                "medication_id": None,
                "key": check_key("opioid duration", duration["first_page"], text),
                "text": text,
                "page": duration["first_page"],
            }
        )
    return checks


def with_settled_opioids(
    view: dict[str, Any], settled: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    """The opioid view with each finding marked settled or still open.

    The totals and marks do not move when a person settles a finding. Only
    the count of what is left to look at does.
    """

    checks = [{**item, **marked(item["key"], settled)} for item in opioid_checks(view)]
    return {
        **view,
        "checks": checks,
        "attention": sum(1 for item in checks if not item["settled"]),
        "settled_checks": sum(1 for item in checks if item["settled"]),
        # Warnings no doctor has cleared, whether or not a reviewer checked them.
        "awaiting_doctor": sum(1 for item in checks if not item["cleared"]),
    }


def _level(total: float, settings: dict[str, Any]) -> str:
    if total > settings["high_above"]:
        return "high"
    if total >= settings["caution_at"]:
        return "caution"
    return "below"


def _name(medication: Medication) -> str:
    cell = medication.medication_name
    return drug_of((cell.normalized or cell.raw or "").lower())


def _value(medication: Medication, field: str) -> str | None:
    cell = medication.field(field)  # type: ignore[arg-type]
    if cell.human_status == "rejected":
        return None
    return cell.normalized or cell.raw


def _active(extraction: Extraction) -> list[Medication]:
    return [
        medication
        for medication in extraction.medications
        if medication.medication_name.human_status != "rejected" and _name(medication)
    ]


def _evidence(medication: Medication) -> dict[str, Any]:
    return {
        "medication_id": medication.id,
        "medication_name": _name(medication),
        "page": medication.source_page or medication.medication_name.page,
        "source_text": medication.source_text or medication.medication_name.source_text or "",
    }


def _current_rows(
    extraction: Extraction, timelines: dict[str, Any], wanted
) -> dict[str, tuple[Medication, bool]]:
    """One row per drug: the one the history calls current, else the first.

    A case can hold an old dose beside the new one. Counting both would
    double the drug. Returns the row and whether other rows were set aside.
    """

    grouped: dict[str, list[Medication]] = {}
    for medication in _active(extraction):
        if wanted(_name(medication)):
            grouped.setdefault(_name(medication), []).append(medication)
    chosen: dict[str, tuple[Medication, bool]] = {}
    for name, rows in grouped.items():
        timeline = timelines.get(name)
        if timeline and timeline["status"] == "stopped":
            continue
        current = (timeline or {}).get("current") or {}
        match = next(
            (
                row
                for row in rows
                if current.get("dose") and row.dose.normalized == current["dose"]
            ),
            None,
        )
        chosen[name] = (match or rows[-1], len(rows) > 1)
    return chosen


def _current_lines(
    extraction: Extraction, timelines: dict[str, Any], factors: dict[str, Any]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    lines: list[dict[str, Any]] = []
    uncounted: list[dict[str, Any]] = []
    from medextract.packet import check_packet

    # A page filed for someone else never adds to this patient's total.
    other_pages = {item["page"] for item in check_packet(extraction)["other_patient"]}
    rows = _current_rows(extraction, timelines, lambda name: opioid_in(name, factors) is not None)
    for name, (medication, others) in sorted(rows.items()):
        dose, frequency = _value(medication, "dose"), _value(medication, "frequency")
        worked = daily_mme(name, dose, frequency, factors, medication.source_text)
        if medication.source_page in other_pages:
            worked = {"mme": None, "reason": "read from a page for another patient"}
        base = {
            **_evidence(medication),
            "dose": dose,
            "frequency": frequency,
            "unreviewed": any(
                medication.field(field).review_required  # type: ignore[arg-type]
                for field in ("medication_name", "dose", "frequency")
            ),
            "other_doses_on_file": others,
        }
        if worked["mme"] is None:
            uncounted.append({**base, "reason": worked["reason"]})
        else:
            lines.append({**base, **worked})
    return lines, uncounted


def _sedatives(
    extraction: Extraction, timelines: dict[str, Any], sedatives: dict[str, str]
) -> list[dict[str, Any]]:
    rows = _current_rows(
        extraction, timelines, lambda name: sedative_in(name, sedatives) is not None
    )
    return [
        {
            **_evidence(medication),
            "dose": _value(medication, "dose"),
            "frequency": _value(medication, "frequency"),
            "kind": sedatives[sedative_in(name, sedatives) or ""].replace("_", " "),
            "unreviewed": medication.medication_name.review_required,
        }
        for name, (medication, _others) in sorted(rows.items())
    ]


def _over_time(timelines: dict[str, Any], factors: dict[str, Any]) -> list[dict[str, Any]]:
    """The total at each dated change, from the medication history."""

    changes: list[tuple[str, str, float, int]] = []
    for name, timeline in timelines.items():
        if opioid_in(name, factors) is None:
            continue
        for event in timeline["events"]:
            if not event["date"] or event["kind"] in {"differs", "mentioned", "held"}:
                continue
            if event["other_patient"]:
                continue
            if event["kind"] == "stopped":
                changes.append((event["date"], name, 0.0, event["page"]))
                continue
            worked = daily_mme(
                name, event["dose"], event["frequency"], factors, event.get("source_text")
            )
            if worked["mme"] is not None:
                changes.append((event["date"], name, worked["mme"], event["page"]))
    running: dict[str, float] = {}
    steps: list[dict[str, Any]] = []
    for day, name, mme, page in sorted(changes):
        running[name] = mme
        total = round(sum(running.values()), 1)
        if steps and steps[-1]["date"] == day:
            steps[-1].update(total_mme=total)
            steps[-1]["pages"] = sorted({*steps[-1]["pages"], page})
            continue
        steps.append({"date": day, "total_mme": total, "pages": [page]})
    return steps


def _duration(
    extraction: Extraction, timelines: dict[str, Any], settings: dict[str, Any]
) -> dict[str, Any] | None:
    """Days of opioid use the packet shows, and the two dates they run between."""

    from medextract.history import page_dates

    factors = settings["factors"]
    starts: list[tuple[str, int]] = []
    stops: list[str] = []
    still_taking = False
    for name, timeline in timelines.items():
        if opioid_in(name, factors) is None:
            continue
        dated = [event for event in timeline["events"] if event["date"]]
        if dated:
            first = min(dated, key=lambda event: event["date"])
            starts.append((first["date"], first["page"]))
        if timeline["status"] == "stopped":
            stops.extend(event["date"] for event in dated if event["kind"] == "stopped")
        elif timeline["status"] != "mentioned":
            still_taking = True
    for medication in _active(extraction):
        started = _value(medication, "start_date")
        if opioid_in(_name(medication), factors) and started and _is_date(started):
            starts.append((started, medication.start_date.page or medication.source_page or 1))
    if not starts:
        return None
    first_date, first_page = min(starts)
    latest_page = max(page_dates(extraction).values(), default=None)
    if still_taking:
        last_date = max([day for day in (latest_page, first_date) if day])
    else:
        last_date = max(stops, default=latest_page or first_date)
    days = (date.fromisoformat(last_date) - date.fromisoformat(first_date)).days
    return {
        "first_date": first_date,
        "first_page": first_page,
        "last_date": last_date,
        "still_taking": still_taking,
        "days": max(days, 0),
        "threshold": settings["days"],
        "over": days >= settings["days"],
    }


def _is_date(value: str) -> bool:
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True
