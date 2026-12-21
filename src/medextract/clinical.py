"""Apply the written medication rules to one extracted case.

The rules live in ``config/clinical_rules.yaml``. They are illustrative and
no clinician has signed them off. A finding is evidence for a person to read:
it names the rule, the medications it rests on, and the page each one came
from. Nothing here approves or denies a request.

Rules run on the working copy of a case, so a reviewer's edit changes the
findings. A medication whose name was rejected is left out. A finding that
rests on a value still waiting for review says so.
"""

from __future__ import annotations

import re
from contextvars import ContextVar
from functools import lru_cache
from itertools import combinations
from pathlib import Path
from typing import Any

import yaml

from medextract.models import Extraction, Medication
from medextract.normalize import drug_of
from medextract.paths import config_dir

_FIELD_LABELS = {
    "dose": "dose",
    "frequency": "frequency",
    "start_date": "start date",
    "prescriber": "prescriber",
}
_PER_DAY = {
    "once daily": 1.0,
    "at bedtime": 1.0,
    "twice daily": 2.0,
    "three times daily": 3.0,
    "four times daily": 4.0,
    "five times daily": 5.0,
    "six times daily": 6.0,
}
_VIEWS: ContextVar[dict[int, dict[str, Any]] | None] = ContextVar("opioid_views", default=None)
_EVERY_HOURS = re.compile(r"^every (\d{1,2}) hours")
# A range: "every 4 to 6 hours", "2 to 3 times daily".
_HOURS_RANGE = re.compile(r"^every (\d{1,2}) to (\d{1,2}) hours")
_TIMES_RANGE = re.compile(r"^(\d) to (\d) times daily")
_DOSE = re.compile(r"^(\d+(?:\.\d+)?)\s*([A-Za-zµ]+)$")
_TYPES = {
    "max_daily_dose",
    "duplicate_class",
    "interaction",
    "step_therapy",
    "complete_order",
    "opioid_daily_total",
    "opioid_with_sedative",
    "opioid_duration",
}


def rules_path() -> Path:
    return config_dir() / "clinical_rules.yaml"


def load_rules(path: Path | None = None) -> dict[str, Any]:
    target = path or rules_path()
    return _load_rules(str(target), target.stat().st_mtime)


@lru_cache(maxsize=8)
def _load_rules(path: str, mtime: float) -> dict[str, Any]:
    del mtime
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    rules = data.get("rules") or []
    seen: set[str] = set()
    for rule in rules:
        if rule.get("type") not in _TYPES:
            raise ValueError(f"Rule {rule.get('id')!r} has an unknown type {rule.get('type')!r}")
        if not rule.get("id") or rule["id"] in seen:
            raise ValueError(f"Rule id {rule.get('id')!r} is missing or repeated")
        seen.add(rule["id"])
    classes = {
        name: {str(member).lower() for member in members}
        for name, members in (data.get("classes") or {}).items()
    }
    return {"version": data.get("version"), "classes": classes, "rules": rules}


def doses_per_day(frequency: str | None) -> float | None:
    """Doses per day for a normalized frequency.

    As-needed counts at its ceiling, and a range at the most it allows:
    "every 4 to 6 hours" is six a day, "2 to 3 times daily" is three.
    """

    if not frequency:
        return None
    base = frequency.removesuffix(" as needed").strip()
    if base in _PER_DAY:
        return _PER_DAY[base]
    hours = _HOURS_RANGE.match(base)
    if hours:
        shortest = min(int(hours.group(1)), int(hours.group(2)))
        return 24 / shortest if shortest > 0 else None
    times = _TIMES_RANGE.match(base)
    if times:
        return float(max(int(times.group(1)), int(times.group(2))))
    interval = _EVERY_HOURS.match(base)
    if interval and int(interval.group(1)) > 0:
        return 24 / int(interval.group(1))
    return None


def is_range(frequency: str | None) -> bool:
    """Whether a normalized frequency is a range that was counted at its most."""

    base = (frequency or "").removesuffix(" as needed").strip()
    return bool(_HOURS_RANGE.match(base) or _TIMES_RANGE.match(base))


def parse_dose(dose: str | None) -> tuple[float, str] | None:
    """Return (amount, unit) for a single-strength dose such as ``10 mg``."""

    if not dose:
        return None
    match = _DOSE.match(dose.strip())
    if not match:
        return None
    return float(match.group(1)), match.group(2).lower()


def evaluate_rules(extraction: Extraction, rules: dict[str, Any] | None = None) -> dict[str, Any]:
    book = rules or load_rules()
    active = [med for med in extraction.medications if _active(med)]
    findings: list[dict[str, Any]] = []
    checked = []
    # The three opioid rules read the same view. It is worked out once.
    views = _VIEWS.set({})
    try:
        found_by_rule = [
            _HANDLERS[rule["type"]](rule, active, extraction, book["classes"])
            for rule in book["rules"]
        ]
    finally:
        _VIEWS.reset(views)
    for rule, found in zip(book["rules"], found_by_rule, strict=True):
        for index, finding in enumerate(found, start=1):
            finding.update(
                {
                    "id": f"{rule['id']}-{index}",
                    "rule_id": rule["id"],
                    "rule_title": rule["title"],
                    "severity": finding.pop("severity_override", None)
                    or rule.get("severity", "medium"),
                }
            )
        findings.extend(found)
        checked.append(
            {
                "id": rule["id"],
                "type": rule["type"],
                "title": rule["title"],
                "text": " ".join(str(rule.get("text", "")).split()),
                "severity": rule.get("severity", "medium"),
                "flags": sum(1 for item in found if item["status"] == "flag"),
                "met": sum(1 for item in found if item["status"] == "met"),
            }
        )
    return {
        "case_id": extraction.case_id,
        "rules_version": book["version"],
        "note": (
            "Illustrative rules on synthetic records. A finding is evidence for a "
            "reviewer, not a decision."
        ),
        "medications_checked": len(active),
        "flag_count": sum(1 for item in findings if item["status"] == "flag"),
        "rules": checked,
        "findings": findings,
    }


def _active(med: Medication) -> bool:
    return med.medication_name.human_status != "rejected" and bool(_name(med))


def _name(med: Medication) -> str:
    return drug_of((med.medication_name.normalized or med.medication_name.raw or "").lower())


def _value(med: Medication, field: str) -> str | None:
    cell = med.field(field)  # type: ignore[arg-type]
    if cell.human_status == "rejected":
        return None
    return cell.normalized or cell.raw


def _evidence(med: Medication) -> dict[str, Any]:
    return {
        "medication_id": med.id,
        "medication_name": _name(med),
        "page": med.source_page or med.medication_name.page,
        "source_text": med.source_text or med.medication_name.source_text or "",
    }


def _finding(status: str, message: str, meds: list[Medication], fields: tuple[str, ...]) -> dict:
    waiting = any(
        med.field(field).review_required  # type: ignore[arg-type]
        for med in meds
        for field in ("medication_name", *fields)
    )
    return {
        "status": status,
        "message": message,
        "evidence": [_evidence(med) for med in meds],
        "unreviewed": waiting,
    }


def _matches(spec: str, name: str, classes: dict[str, set[str]]) -> bool:
    spec = spec.lower()
    if spec.startswith("class:"):
        return name in classes.get(spec.removeprefix("class:"), set())
    return name == spec


def _amount(value: float) -> str:
    return f"{value:g}"


def _max_daily_dose(rule, meds, extraction, classes) -> list[dict]:
    del extraction, classes
    limits = {str(item["drug"]).lower(): item for item in rule.get("limits") or []}
    found = []
    for med in meds:
        limit = limits.get(_name(med))
        dose = parse_dose(_value(med, "dose"))
        per_day = doses_per_day(_value(med, "frequency"))
        if not limit or not dose or per_day is None:
            continue
        amount, unit = dose
        if unit != str(limit["unit"]).lower():
            continue
        total = amount * per_day
        if total > float(limit["max_per_day"]):
            found.append(
                _finding(
                    "flag",
                    f"{_name(med)} adds up to {_amount(total)} {unit} a day "
                    f"({_value(med, 'dose')}, {_value(med, 'frequency')}). "
                    f"The written maximum is {_amount(float(limit['max_per_day']))} {unit}.",
                    [med],
                    ("dose", "frequency"),
                )
            )
    return found


def _duplicate_class(rule, meds, extraction, classes) -> list[dict]:
    del extraction
    found = []
    for class_name in rule.get("classes") or []:
        members = classes.get(class_name, set())
        by_name: dict[str, Medication] = {}
        for med in meds:
            if _name(med) in members:
                by_name.setdefault(_name(med), med)
        if len(by_name) > 1:
            label = class_name.replace("_", " ")
            found.append(
                _finding(
                    "flag",
                    f"{' and '.join(sorted(by_name))} are both in the {label} class.",
                    list(by_name.values()),
                    (),
                )
            )
    return found


def _interaction(rule, meds, extraction, classes) -> list[dict]:
    del extraction
    found = []
    seen: set[tuple[str, str]] = set()
    for pair in rule.get("pairs") or []:
        for first, second in combinations(meds, 2):
            names = (_name(first), _name(second))
            if names[0] == names[1]:
                continue
            forward = _matches(pair["a"], names[0], classes) and _matches(
                pair["b"], names[1], classes
            )
            backward = _matches(pair["a"], names[1], classes) and _matches(
                pair["b"], names[0], classes
            )
            key = tuple(sorted(names))
            if not (forward or backward) or key in seen:
                continue
            seen.add(key)  # type: ignore[arg-type]
            found.append(
                _finding(
                    "flag",
                    f"{names[0]} with {names[1]}. {pair.get('why', '').strip()}".strip(),
                    [first, second],
                    (),
                )
            )
    return found


def _step_therapy(rule, meds, extraction, classes) -> list[dict]:
    del classes
    found = []
    by_name = {_name(med): med for med in meds}
    for step in rule.get("steps") or []:
        med = by_name.get(str(step["drug"]).lower())
        if med is None:
            continue
        first_line = [str(name).lower() for name in step.get("first_line") or []]
        listed = [by_name[name] for name in first_line if name in by_name]
        if listed:
            found.append(
                _finding(
                    "met",
                    f"{_name(med)} is listed and the first-line medication "
                    f"{_name(listed[0])} is on the medication list.",
                    [med, listed[0]],
                    (),
                )
            )
            continue
        mention = _mention(extraction, first_line)
        if mention:
            name, page, line = mention
            finding = _finding(
                "met",
                f"{_name(med)} is listed and the first-line medication {name} is "
                f"mentioned on page {page}, though it is not on the medication list.",
                [med],
                (),
            )
            finding["evidence"].append(
                {"medication_id": None, "medication_name": name, "page": page, "source_text": line}
            )
            found.append(finding)
            continue
        found.append(
            _finding(
                "flag",
                f"{_name(med)} is listed, but no first-line medication "
                f"({', '.join(first_line)}) was found in the packet.",
                [med],
                (),
            )
        )
    return found


def _mention(extraction: Extraction, names: list[str]) -> tuple[str, int, str] | None:
    for page in extraction.pages:
        for line in page.text.splitlines():
            lowered = line.lower()
            for name in names:
                if re.search(rf"\b{re.escape(name)}\b", lowered):
                    return name, page.page, line.strip()[:300]
    return None


def _complete_order(rule, meds, extraction, classes) -> list[dict]:
    del extraction, classes
    required = [field for field in rule.get("required") or [] if field in _FIELD_LABELS]
    found = []
    for med in meds:
        missing = [field for field in required if not _value(med, field)]
        if missing:
            labels = ", ".join(_FIELD_LABELS[field] for field in missing)
            found.append(
                _finding("flag", f"{_name(med)} has no {labels}.", [med], tuple(missing))
            )
    return found


def _opioid_view(extraction: Extraction) -> dict[str, Any]:
    # Imported here: the opioid arithmetic reads the medication history, and
    # the history reads this module.
    from medextract.opioids import opioid_view

    kept = _VIEWS.get()
    if kept is None:
        return opioid_view(extraction)
    if id(extraction) not in kept:
        kept[id(extraction)] = opioid_view(extraction)
    return kept[id(extraction)]


def _by_id(meds: list[Medication], lines: list[dict]) -> list[Medication]:
    wanted = {line["medication_id"] for line in lines}
    return [med for med in meds if med.id in wanted]


def _opioid_daily_total(rule, meds, extraction, classes) -> list[dict]:
    del classes
    view = _opioid_view(extraction)
    if view["level"] == "below":
        return []
    parts = ", ".join(f"{line['medication_name']} {_amount(line['mme'])}" for line in view["lines"])
    ceiling = (
        " An as-needed order is counted at the most it allows."
        if view["as_needed_counted"]
        else ""
    )
    if view.get("range_counted"):
        ceiling += " A range such as every 4 to 6 hours is counted at its most."
    if view["level"] == "high":
        limit = f"above the {_amount(float(rule.get('high_above', 90)))} high-dose mark"
    else:
        limit = f"at or above the {_amount(float(rule.get('caution_at', 50)))} reassess mark"
    finding = _finding(
        "flag",
        f"Opioids add up to {_amount(view['total_mme'])} morphine milligram equivalents a "
        f"day ({parts}), {limit}.{ceiling}",
        _by_id(meds, view["lines"]),
        ("dose", "frequency"),
    )
    if view["level"] != "high":
        finding["severity_override"] = "medium"
    return [finding]


def _opioid_with_sedative(rule, meds, extraction, classes) -> list[dict]:
    del rule, classes
    view = _opioid_view(extraction)
    if not view["overlap"]:
        return []
    opioids = [*view["lines"], *view["uncounted"]]
    names = " and ".join(sorted({line["medication_name"] for line in opioids}))
    found = []
    for sedative in view["sedatives"]:
        found.append(
            _finding(
                "flag",
                f"{names} with {sedative['medication_name']}, a {sedative['kind']}. "
                "Taken together they add to drowsiness and slowed breathing.",
                _by_id(meds, [*opioids, sedative]),
                (),
            )
        )
    return found


def _opioid_duration(rule, meds, extraction, classes) -> list[dict]:
    del rule, classes
    view = _opioid_view(extraction)
    duration = view["duration"]
    if not duration or not duration["over"]:
        return []
    until = "the latest dated page" if duration["still_taking"] else "the last stop"
    return [
        _finding(
            "flag",
            f"Opioid use runs {duration['days']} days, from {duration['first_date']} to "
            f"{duration['last_date']} ({until}). The mark is {duration['threshold']} days.",
            _by_id(meds, [*view["lines"], *view["uncounted"]]),
            ("start_date",),
        )
    ]


_HANDLERS = {
    "opioid_daily_total": _opioid_daily_total,
    "opioid_with_sedative": _opioid_with_sedative,
    "opioid_duration": _opioid_duration,
    "max_daily_dose": _max_daily_dose,
    "duplicate_class": _duplicate_class,
    "interaction": _interaction,
    "step_therapy": _step_therapy,
    "complete_order": _complete_order,
}
