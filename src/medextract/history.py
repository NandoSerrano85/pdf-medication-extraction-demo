"""Medication history across a whole file: started, raised, lowered, stopped.

The extraction answers "what is this patient on". A reviewer judging medical
necessity also asks "what changed, when, and who changed it". This module
reads every page of a case again and lines up each mention of a drug by date,
so one drug becomes one line of dated events, each with the page behind it.

This is the simple version: it works from dates, doses and a short list of
plain words (started, increased, stopped, held). It does not understand
sentences. Research systems get a whole change right about 6 times in 10, so
nothing here is presented as certain:

* An event the page states in words ("Increased ... to 10 mg") is marked
  ``stated``.
* An event worked out only because two pages give different doses is marked
  ``worked_out`` and carries a check reason.
* Two providers giving different doses with no change written down is not
  resolved either way. It is shown as a disagreement for a person to settle.

The history is evidence for a reviewer. It never changes an extracted value
and it is rebuilt from the working copy of the case on every read, so it has
no state of its own to go stale.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from medextract.checks import check_key, marked
from medextract.clinical import doses_per_day, load_rules, parse_dose
from medextract.dictionary import dictionary, drug_names
from medextract.models import Extraction
from medextract.normalize import (
    DOSE_RE,
    NAME_ALIASES,
    drug_of,
    find_dates,
    normalize_dose,
    normalize_frequency,
    normalize_name,
    normalize_prescriber,
    reading_dates_of,
)
from medextract.packet import check_pages
from medextract.rules import _MAX_ROW_CELLS, _is_row_start

NOTE = (
    "Built by lining up every mention of a drug by date. A change marked "
    "\"worked out\" was not written in the record: check it against the pages."
)

LABELS = {
    "started": "Started",
    "listed": "Listed",
    "raised": "Raised",
    "lowered": "Lowered",
    "changed": "Changed",
    "stopped": "Stopped",
    "held": "On hold",
    "restarted": "Listed again after a stop",
    "differs": "Different dose on another page",
    "mentioned": "Mentioned",
}
_CHANGE_KINDS = {"raised", "lowered", "changed", "stopped", "held", "restarted", "differs"}

# A line such as "Date of service: March 10, 2025" dates the whole page.
_PAGE_DATE = re.compile(
    r"^\s*(?:date of (?:service|visit|request|discharge)|visit date|service date|request date|"
    r"referral date|letter date|addendum date|sheet date|note date|list reconciled|"
    r"reconciled|discharged|seen on|dictated on)\s*[:\-]\s*(?P<rest>\S.*)$",
    re.IGNORECASE,
)
# "Clinic note 3/14/2025": a heading that ends in a date.
_HEADING_DATE = re.compile(r"^\s*[A-Za-z][A-Za-z /\-]{2,40}\s+(?P<rest>\d{1,2}/\d{1,2}/\d{4})\s*$")
_PAGE_AUTHOR = re.compile(
    r"\b(?:ordering provider|requesting provider|referring provider|attending|prescriber|"
    r"provider|seen by|author)\s*[:\-]\s*(Dr\.?\s+[A-Za-z]+(?:[\s\-][A-Za-z]+){1,2})",
    re.IGNORECASE,
)
# A page that says it is not the final version of a note.
_DRAFT = re.compile(
    r"\b(?:draft|preliminary|unsigned|not (?:yet )?(?:signed|reviewed|finali[sz]ed)|"
    r"pending (?:signature|review)|ai[- ]generated|auto[- ]generated)\b",
    re.I,
)
_SPOKEN_AUTHOR = re.compile(
    r"\b(?:this is|dictated by)\s+(Dr\.?\s+[A-Z][a-z]+\s+[A-Z][a-z]+)", re.IGNORECASE
)

# What a word before the drug name says happened to it.
_BEFORE: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("stop", re.compile(r"\b(?:stop(?:ped)?|discontinued?|d/c'?d?|dc'?d|ceased)\b", re.I)),
    ("hold", re.compile(r"\b(?:hold|held)\b", re.I)),
    ("increase", re.compile(r"\b(?:increased?|raised?|titrated? up|uptitrated?)\b", re.I)),
    (
        "decrease",
        re.compile(r"\b(?:decreased?|reduced?|lowered?|tapered?|weaned?|cut back)\b", re.I),
    ),
    ("change", re.compile(r"\b(?:changed?|adjusted|switched)\b", re.I)),
    (
        "start",
        re.compile(r"\b(?:start(?:ed)?|new|initiated?|added|began|begin|prescribed)\b", re.I),
    ),
    ("continue", re.compile(r"\b(?:continued?|resumed?|remains on|still on|unchanged)\b", re.I)),
)
# What the words after the drug say. Only the meanings that are safe to read
# this way: "Start date:" after a drug is a label, not a new start.
_AFTER: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("not_prescribed", re.compile(r"\bnot prescribed\b", re.I)),
    ("not_filled", re.compile(r"\bnot filled\b", re.I)),
    ("stop", re.compile(r"\b(?:discontinued|stopped|d/c'?d|do not restart)\b", re.I)),
    ("increase", re.compile(r"\b(?:increased|raised)\s+(?:from|to)\b", re.I)),
    ("decrease", re.compile(r"\b(?:decreased|reduced|lowered|tapered)\s+(?:from|to)\b", re.I)),
)
_NOT_AN_ACTION = re.compile(r"\b(?:start date|do not restart|not a new order)\b", re.I)
_EARLIER_DOSE = re.compile(rf"\b(?:was|from|previously)\s+(?P<dose>{DOSE_RE.pattern})", re.I)
_START_CUE = re.compile(
    r"(?:start(?:ed|ing)?(?: date)?|since|first dose|began|ordered|rx)\s*(?:on\s*)?[:\-]?\s*$",
    re.I,
)
# A sentence with no drug in it that still belongs to the order before it.
_CONTINUES = re.compile(
    r"^\s*(?:start date|prescriber|ordered by|ordering provider|discontinued|do not restart|"
    r"not prescribed|effective|first dose)\b",
    re.I,
)
_ABBREVIATION = re.compile(r"\b(Dr|Mr|Mrs|Ms|Jr|Sr|No)\.\s+")
_SENTENCE_END = re.compile(r"(?<=[.;])\s+(?=[A-Z])")
_PASSIVE_STOP = re.compile(
    r"\s*(?:was|were|has been|is)?\s*(?:discontinued|stopped|held)\b", re.I
)
# How far before a drug name an action word may sit and still be about it.
_ACTION_REACH = 28
# How far after a drug name its dose may sit ("Metformin ER, 1000 mg").
_DOSE_REACH = 24
_MAX_SNIPPET = 300


@dataclass
class Mention:
    """One place in the file where a drug is named with a dose or an action."""

    drug: str
    page: int
    order: int
    page_kind: str
    source_text: str
    action: str | None = None
    # The word the page itself used ("held", "discontinued"), never reworded.
    wording: str | None = None
    # The page is marked as a draft, so a final note outranks it.
    draft: bool = False
    # The page this was read from names a different patient.
    other_patient: str | None = None
    dose: str | None = None
    frequency: str | None = None
    earlier_dose: str | None = None
    when: str | None = None
    start_claim: str | None = None
    page_date: str | None = None
    prescriber: str | None = None
    # "Hold ... if vomiting": an instruction for later, not something that happened.
    conditional: bool = False

    @property
    def date(self) -> str | None:
        return self.when or self.page_date


@dataclass
class _State:
    dose: str | None = None
    frequency: str | None = None
    prescriber: str | None = None
    page: int | None = None
    stopped: bool = False
    event: dict[str, Any] | None = field(default=None, repr=False)


def build_history(extraction: Extraction, original: Extraction | None = None) -> dict[str, Any]:
    """One dated line of events per drug, for every drug the file mentions.

    ``original`` is the extraction as the pipeline wrote it. With it, a name a
    reviewer corrected is followed: the pages still spell it the old way.
    """

    linked, _renamed = _extracted_names(extraction, original)
    # Dates on the pages are read the way this document writes them.
    with reading_dates_of([page.text for page in extraction.pages]):
        mentions = find_mentions(extraction, original)
    by_drug: dict[str, list[Mention]] = {}
    for mention in mentions:
        by_drug.setdefault(mention.drug, []).append(mention)
    drugs = []
    for name, group in by_drug.items():
        timeline = _timeline(name, group)
        if timeline is None:
            continue
        timeline["medication_ids"] = linked.get(name, [])
        drugs.append(timeline)
    drugs.sort(key=lambda item: (not item["needs_check"], not item["changes"], item["name"]))
    return {
        "case_id": extraction.case_id,
        "note": NOTE,
        "drug_count": len(drugs),
        "change_count": sum(item["changes"] for item in drugs),
        "check_count": sum(1 for item in drugs if item["needs_check"]),
        "drugs": drugs,
    }


def find_mentions(extraction: Extraction, original: Extraction | None = None) -> list[Mention]:
    """Every dosed, stopped or held mention of a known drug, in reading order."""

    linked, renamed = _extracted_names(extraction, original)
    vocabulary = _vocabulary(tuple(sorted({*linked, *renamed})))
    found: list[Mention] = []
    order = 0
    # A copy of a page says nothing new, so it is not a second sighting.
    packet = check_pages([(page.page, page.text) for page in extraction.pages])
    copies = {item["page"] for item in packet["copies"]}
    other = {item["page"]: item["name"] for item in packet["other_patient"]}
    for page in extraction.pages:
        if page.page in copies:
            continue
        page_date = _page_date(page.text)
        author = _page_author(page.text, spoken=page.kind == "voice")
        draft = bool(_DRAFT.search(page.text))
        for statement in _statements(page.text, vocabulary):
            for mention in _read_statement(statement, vocabulary):
                # A name a reviewer corrected follows the correction.
                mention.drug = renamed.get(mention.drug, mention.drug)
                mention.page = page.page
                mention.page_kind = page.kind
                mention.page_date = page_date
                mention.draft = draft
                if page.page in other:
                    mention.other_patient = other[page.page] or "another patient"
                mention.prescriber = mention.prescriber or author
                mention.order = order
                order += 1
                found.append(mention)
    return found


def _extracted_names(
    extraction: Extraction, original: Extraction | None = None
) -> tuple[dict[str, list[str]], dict[str, str]]:
    """Medication ids by name, and the corrected name for each name as first read."""

    first_read = {
        medication.id: _name_of(medication)
        for medication in (original.medications if original else [])
    }
    linked: dict[str, list[str]] = {}
    renamed: dict[str, str] = {}
    for medication in extraction.medications:
        name = _name_of(medication)
        if not name:
            continue
        linked.setdefault(name, []).append(medication.id)
        read = first_read.get(medication.id)
        if read and read != name and medication.medication_name.human_status == "edited":
            renamed[read] = name
    return linked, renamed


def _name_of(medication: Any) -> str:
    cell = medication.medication_name
    return drug_of((cell.normalized or normalize_name(cell.raw) or "").lower())


@lru_cache(maxsize=1)
def _known_names() -> frozenset[str]:
    """Names from the drug dictionary, the short correction list and the
    written rules, plus aliases."""

    names = set(drug_names()) | dictionary().names
    book = load_rules()
    for members in book["classes"].values():
        names.update(members)
    for rule in book["rules"]:
        names.update(str(item["drug"]).lower() for item in rule.get("limits") or [])
        for step in rule.get("steps") or []:
            names.add(str(step["drug"]).lower())
            names.update(str(name).lower() for name in step.get("first_line") or [])
        for pair in rule.get("pairs") or []:
            names.update(
                str(pair[side]).lower()
                for side in ("a", "b")
                if not str(pair[side]).startswith("class:")
            )
    names.update(NAME_ALIASES)
    return frozenset(name for name in names if len(name) >= 3)


@lru_cache(maxsize=256)
def _vocabulary(extra: tuple[str, ...]) -> re.Pattern[str]:
    names = sorted({*_known_names(), *extra}, key=len, reverse=True)
    body = "|".join(re.escape(name).replace(r"\ ", r"\s+") for name in names)
    return re.compile(rf"(?<![A-Za-z])(?:{body})(?![A-Za-z])", re.IGNORECASE)


def page_dates(extraction: Extraction) -> dict[int, str]:
    """The date each page carries, for the pages that have one."""

    with reading_dates_of([page.text for page in extraction.pages]):
        found = {page.page: _page_date(page.text) for page in extraction.pages}
    return {number: day for number, day in found.items() if day}


def _page_date(text: str) -> str | None:
    for line in text.splitlines():
        match = _PAGE_DATE.match(line) or _HEADING_DATE.match(line)
        if match:
            dates = find_dates(match.group("rest"))
            if dates:
                return min(dates)[1]
    return None


def _page_author(text: str, *, spoken: bool) -> str | None:
    for line in text.splitlines():
        match = _PAGE_AUTHOR.search(line)
        if not match and spoken:
            match = _SPOKEN_AUTHOR.search(line)
        if match:
            tidy = normalize_prescriber(match.group(1))
            if tidy:
                return tidy
    return None


def _sentences(line: str) -> list[str]:
    protected = _ABBREVIATION.sub(lambda match: f"{match.group(1)}.\x00", line.strip())
    return [
        part.replace("\x00", " ").strip()
        for part in _SENTENCE_END.split(protected)
        if part.strip()
    ]


def _statements(text: str, vocabulary: re.Pattern[str]) -> list[str]:
    """Group a page into orders: a sentence naming a drug, plus its trailing labels."""

    statements: list[str] = []
    current: list[str] = []
    for line in _join_table_rows(text.splitlines()):
        for piece in _sentences(line):
            names_drug = bool(vocabulary.search(piece))
            dangling = bool(current) and current[-1].rstrip().endswith(":")
            if current and (dangling or (not names_drug and _CONTINUES.match(piece))):
                current.append(piece)
                continue
            if current:
                statements.append(" ".join(current))
                current = []
            if names_drug:
                current = [piece]
    if current:
        statements.append(" ".join(current))
    return statements


def _join_table_rows(lines: list[str]) -> list[str]:
    """Put a table row whose cells came out one per line back on one line."""

    joined: list[str] = []
    index = 0
    while index < len(lines):
        if not _is_row_start(lines, index):
            joined.append(lines[index])
            index += 1
            continue
        end = index + 2
        while end < len(lines) and end < index + _MAX_ROW_CELLS:
            if _is_row_start(lines, end) or not lines[end].strip():
                break
            end += 1
        joined.append(" ".join(cell.strip() for cell in lines[index:end]))
        index = end
    return joined


def _read_statement(statement: str, vocabulary: re.Pattern[str]) -> list[Mention]:
    spans: list[tuple[int, int, str]] = []
    for match in vocabulary.finditer(statement):
        name = normalize_name(match.group(0))
        if not name:
            continue
        if spans and spans[-1][2] == name and match.start() - spans[-1][1] <= 3:
            # "Lipitor (atorvastatin)": the brand and its generic are one mention.
            spans[-1] = (spans[-1][0], match.end(), name)
            continue
        if spans and normalize_name(statement[spans[-1][0] : match.end()]) == name:
            spans[-1] = (spans[-1][0], match.end(), name)
            continue
        spans.append((match.start(), match.end(), name))
    mentions: list[Mention] = []
    for index, (start, end, name) in enumerate(spans):
        previous_end = spans[index - 1][1] if index else 0
        next_start = spans[index + 1][0] if index + 1 < len(spans) else len(statement)
        before = statement[previous_end:start]
        after = statement[end:next_start]
        action, wording = _action_before(before) or _action_after(after) or (None, None)
        dose = _dose_after(after) or _dose_before(before)
        if dose is None and action not in {"stop", "hold"}:
            continue
        if dose is None and not _close(before, after):
            continue
        earlier = _EARLIER_DOSE.search(after)
        when, start_claim = _dates(statement, start, next_start, action, alone=len(spans) == 1)
        mentions.append(
            Mention(
                drug=name,
                page=0,
                order=0,
                page_kind="text",
                source_text=statement[:_MAX_SNIPPET],
                action=action,
                wording=wording.lower() if wording else None,
                dose=dose,
                frequency=normalize_frequency(after),
                earlier_dose=normalize_dose(earlier.group("dose")) if earlier else None,
                when=when,
                start_claim=start_claim,
                prescriber=normalize_prescriber(after),
                conditional=bool(re.search(r"\b(?:if|unless|when)\b", after, re.I)),
            )
        )
    return mentions


def _action_before(before: str) -> tuple[str, str] | None:
    """(what happened, the word the page used) from the words before a drug."""

    window = _NOT_AN_ACTION.sub(" ", before)[-_ACTION_REACH:]
    best: tuple[int, str, str] | None = None
    for kind, pattern in _BEFORE:
        for match in pattern.finditer(window):
            if best is None or match.end() > best[0]:
                best = (match.end(), kind, match.group(0))
    return (best[1], best[2]) if best else None


def _action_after(after: str) -> tuple[str, str] | None:
    for kind, pattern in _AFTER:
        match = pattern.search(after)
        if match:
            return kind, match.group(0)
    return None


def _close(before: str, after: str) -> bool:
    """A drug with no dose counts only when the stop or hold word touches it."""

    near_before = _NOT_AN_ACTION.sub(" ", before)[-14:]
    if any(pattern.search(near_before) for kind, pattern in _BEFORE if kind in {"stop", "hold"}):
        return True
    return bool(_PASSIVE_STOP.match(after))


def _dose_after(after: str) -> str | None:
    for match in DOSE_RE.finditer(after):
        if match.start() > _DOSE_REACH:
            return None
        lead = after[: match.start()]
        if re.search(r"\b(?:was|from|previously)\s*$", lead, re.I):
            continue
        return normalize_dose(match.group(0))
    return None


def _dose_before(before: str) -> str | None:
    """"Take 1 tablet (25 mg) of carvedilol": the dose sits just before the name."""

    match = re.search(rf"({DOSE_RE.pattern})\)?\s+(?:of\s+)?$", before, re.I)
    return normalize_dose(match.group(1)) if match else None


def _dates(
    statement: str, start: int, stop: int, action: str | None, *, alone: bool
) -> tuple[str | None, str | None]:
    """(when the action took effect, the start date this mention claims)."""

    region = statement if alone else statement[start:stop]
    when: str | None = None
    claim: str | None = None
    for position, iso in sorted(find_dates(region)):
        cue = bool(_START_CUE.search(region[max(0, position - 24) : position]))
        acts = action in {"start", "stop", "hold", "increase", "decrease", "change"}
        if action == "start":
            when = when or iso
            claim = claim or iso
        elif cue or not acts:
            claim = claim or iso
        else:
            when = when or iso
    return when, claim


def _timeline(name: str, mentions: list[Mention]) -> dict[str, Any] | None:
    # On the same date a draft comes first, so the final note has the last word.
    ordered = sorted(
        mentions,
        key=lambda item: (item.date is None, item.date or "", not item.draft, item.order),
    )
    events: list[dict[str, Any]] = []
    conflicts: list[str] = []
    state = _State()
    for mention in ordered:
        if mention.action in {"not_prescribed", "not_filled"}:
            note = (
                "The page says this was not prescribed here."
                if mention.action == "not_prescribed"
                else "The page says this was not filled."
            )
            events.append(_event("mentioned", mention, "stated", note=note))
            continue
        if mention.action == "stop":
            if state.stopped and events and events[-1]["kind"] == "stopped":
                _also(events[-1], mention)
                continue
            events.append(_event("stopped", mention, "stated", dose=mention.dose or state.dose))
            state.stopped = True
            state.event = events[-1]
            continue
        if mention.action == "hold":
            if mention.conditional:
                note = "The page says to hold it only if something happens. It is not on hold."
                events.append(_event("mentioned", mention, "stated", note=note))
            else:
                events.append(_event("held", mention, "stated", dose=mention.dose or state.dose))
            continue
        if mention.dose is None:
            continue
        event = _dosed_event(mention, state, conflicts)
        if event is None:
            if state.event is not None:
                _also(state.event, mention)
            continue
        events.append(event)
        if event["kind"] != "differs":
            state.dose = mention.dose
            state.frequency = mention.frequency or (
                state.frequency if event["kind"] == "restarted" else None
            )
            state.prescriber = mention.prescriber or state.prescriber
            state.page = mention.page
            state.stopped = False
            state.event = event
    if not events:
        return None
    _settle_start(events, ordered, conflicts)
    _hold_is_not_stop(events, conflicts)
    last = events[-1]["kind"]
    status = (
        "stopped"
        if last == "stopped"
        else "on_hold"
        if last == "held"
        else "mentioned"
        if state.dose is None
        else "active"
    )
    changes = sum(1 for event in events if event["kind"] in _CHANGE_KINDS)
    return {
        "name": name,
        "status": status,
        "current": (
            {"dose": state.dose, "frequency": state.frequency}
            if status in {"active", "on_hold"} and state.dose
            else None
        ),
        "changes": changes,
        "needs_check": bool(conflicts) or any(event["check"] for event in events),
        "conflicts": conflicts,
        "medication_ids": [],
        "events": events,
    }


def _dosed_event(mention: Mention, state: _State, conflicts: list[str]) -> dict[str, Any] | None:
    """The event a dosed mention adds, or None when it repeats what is known."""

    worded = {"increase": "raised", "decrease": "lowered", "change": "changed"}.get(
        mention.action or ""
    )
    checks: list[str] = []
    if state.dose is None and not state.stopped:
        if worded and mention.earlier_dose:
            kind = _direction(mention.earlier_dose, None, mention.dose, None) or worded
            return _event(kind, mention, "stated", earlier=mention.earlier_dose, check=checks)
        if worded:
            return _event(worded, mention, "stated", check=checks)
        return _event("started" if mention.action == "start" else "listed", mention, "stated")
    if state.stopped:
        basis = "stated" if mention.action == "start" else "worked_out"
        if basis == "worked_out":
            checks.append(
                "This drug shows again after a page says it was stopped. "
                "Check which page is the later one."
            )
            if mention.date is None:
                checks.append("No date was found on this page, so the order is a guess.")
        return _event("restarted", mention, basis, check=checks)
    same = mention.dose == state.dose and (
        not mention.frequency or not state.frequency or mention.frequency == state.frequency
    )
    if same and not worded:
        return None
    measured = _direction(state.dose, state.frequency, mention.dose, mention.frequency)
    explicit = worded is not None or mention.action == "start"
    if explicit:
        kind = measured or worded or "changed"
        if worded in {"raised", "lowered"} and measured in {"raised", "lowered"} and (
            worded != measured
        ):
            checks.append(
                f"The page says the dose was {worded}, but the numbers say it was {measured}."
            )
        if mention.earlier_dose and state.dose and mention.earlier_dose != state.dose:
            checks.append(
                f"The page says the earlier dose was {mention.earlier_dose}, but page "
                f"{state.page} says {state.dose}."
            )
        return _event(
            kind,
            mention,
            "stated",
            earlier=mention.earlier_dose or state.dose,
            earlier_frequency=None if mention.earlier_dose else state.frequency,
            check=checks,
        )
    if mention.prescriber and state.prescriber and mention.prescriber != state.prescriber:
        message = (
            f"Two providers give different doses: {state.prescriber} has "
            f"{_regimen(state.dose, state.frequency)} on page {state.page}, and "
            f"{mention.prescriber} has {_regimen(mention.dose, mention.frequency)} on page "
            f"{mention.page}. No page says the dose was changed."
        )
        conflicts.append(message)
        return _event(
            "differs",
            mention,
            "worked_out",
            earlier=state.dose,
            earlier_frequency=state.frequency,
            check=["No page says the dose was changed. See the note on this drug."],
        )
    checks.append(
        f"Worked out from what pages {state.page} and {mention.page} say. "
        "No page says the dose was changed."
    )
    if mention.date is None:
        checks.append("No date was found on this page, so the order is a guess.")
    return _event(
        measured or "changed",
        mention,
        "worked_out",
        earlier=state.dose,
        earlier_frequency=state.frequency,
        check=checks,
    )


def _settle_start(events: list[dict], mentions: list[Mention], conflicts: list[str]) -> None:
    """Use the start dates the pages claim: date the first event, and compare them."""

    claims: dict[str, int] = {}
    for mention in mentions:
        if mention.start_claim and mention.action not in {"stop", "hold"}:
            claims.setdefault(mention.start_claim, mention.page)
    if not claims:
        return
    earliest = min(claims)
    first = events[0]
    doses = {mention.dose for mention in mentions if mention.dose}
    if first["kind"] == "listed":
        if len(doses) <= 1:
            # One dose everywhere: the listing is the start.
            first.update(
                kind="started", label=LABELS["started"], date=earliest, date_basis="stated"
            )
        elif first["date"] is None or earliest < first["date"]:
            claimant = next(item for item in mentions if item.start_claim == earliest)
            events.insert(
                0,
                {
                    **_event("started", claimant, "stated"),
                    "date": earliest,
                    "date_basis": "stated",
                    "dose": None,
                    "frequency": None,
                    "note": "The page gives the start date but not the dose at that time.",
                },
            )
    if len(claims) > 1:
        listed = ", ".join(f"{day} on page {page}" for day, page in sorted(claims.items()))
        conflicts.append(f"The pages give different start dates: {listed}.")


def _hold_is_not_stop(events: list[dict], conflicts: list[str]) -> None:
    """On hold and stopped mean different things. Say so when the pages use both."""

    held = next((event for event in events if event["kind"] == "held"), None)
    stopped = next((event for event in events if event["kind"] == "stopped"), None)
    if held is None or stopped is None:
        return
    conflicts.append(
        f"Page {held['page']} says \"{held['wording'] or 'hold'}\" and page {stopped['page']} "
        f"says \"{stopped['wording'] or 'stopped'}\". On hold and stopped are not the same. "
        "Check which page is the final note."
    )


def _direction(
    old_dose: str | None, old_frequency: str | None, new_dose: str | None, new_frequency: str | None
) -> str | None:
    old, new = parse_dose(old_dose), parse_dose(new_dose)
    if not old or not new or old[1] != new[1]:
        return None
    old_total, new_total = old[0], new[0]
    old_per_day, new_per_day = doses_per_day(old_frequency), doses_per_day(new_frequency)
    if old_per_day and new_per_day:
        old_total, new_total = old[0] * old_per_day, new[0] * new_per_day
    if new_total > old_total:
        return "raised"
    if new_total < old_total:
        return "lowered"
    return "changed"


def _regimen(dose: str | None, frequency: str | None) -> str:
    return " ".join(part for part in (dose, frequency) if part) or "no dose"


def _event(
    kind: str,
    mention: Mention,
    basis: str,
    *,
    dose: str | None = None,
    earlier: str | None = None,
    earlier_frequency: str | None = None,
    note: str | None = None,
    check: list[str] | None = None,
) -> dict[str, Any]:
    checks = list(check or [])
    if mention.other_patient:
        checks.append(
            f"Page {mention.page} is for {mention.other_patient}, not this packet's patient."
        )
    if mention.draft:
        checks.append("This page is marked as a draft. A final note may say something else.")
    if mention.page_kind == "handwriting" and kind in _CHANGE_KINDS:
        checks.append("Read from handwriting. Check it against the page.")
    if mention.page_kind == "voice" and kind in _CHANGE_KINDS:
        checks.append("Heard in a voice note. Check it against the recording.")
    return {
        "kind": kind,
        "label": LABELS[kind],
        "date": mention.date,
        "date_basis": "stated" if mention.when else "page" if mention.page_date else "none",
        "dose": dose or mention.dose,
        "frequency": mention.frequency,
        "earlier_dose": earlier,
        "earlier_frequency": earlier_frequency if earlier else None,
        "prescriber": mention.prescriber,
        "page": mention.page,
        "source_text": mention.source_text,
        "basis": basis,
        "wording": mention.wording,
        "draft": mention.draft,
        "other_patient": bool(mention.other_patient),
        "note": note,
        "check": checks,
        "also": [],
    }


def _also(event: dict[str, Any], mention: Mention) -> None:
    """Record another page that says the same thing as an event."""

    if mention.page == event["page"] and mention.source_text == event["source_text"]:
        return
    event["also"].append(
        {"page": mention.page, "date": mention.date, "source_text": mention.source_text}
    )


def drug_checks(drug: dict[str, Any]) -> list[dict[str, Any]]:
    """Every check on one drug: its disagreements, then each change's checks."""

    checks = [
        {"key": check_key(drug["name"], None, text), "text": text, "page": None}
        for text in drug["conflicts"]
    ]
    for event in drug["events"]:
        for text in event["check"]:
            checks.append(
                {
                    "key": check_key(drug["name"], event["page"], text),
                    "text": text,
                    "page": event["page"],
                }
            )
    seen: set[str] = set()
    return [item for item in checks if not (item["key"] in seen or seen.add(item["key"]))]


def with_settled_checks(
    history: dict[str, Any], settled: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    """The history with each check listed and marked settled or still open.

    ``settled`` maps a check key to who confirmed it and when. A drug needs a
    check only while one of its checks is open. Nothing is removed: a settled
    check stays on the drug with the name of the person who settled it.
    """

    drugs = []
    for drug in history["drugs"]:
        checks = []
        for item in drug_checks(drug):
            checks.append({**item, **marked(item["key"], settled)})
        drugs.append(
            {
                **drug,
                "checks": checks,
                "needs_check": any(not item["settled"] for item in checks),
            }
        )
    drugs.sort(key=lambda item: (not item["needs_check"], not item["changes"], item["name"]))
    return {
        **history,
        "check_count": sum(1 for item in drugs if item["needs_check"]),
        "open_checks": sum(1 for d in drugs for item in d["checks"] if not item["settled"]),
        "settled_checks": sum(1 for d in drugs for item in d["checks"] if item["settled"]),
        # Warnings no doctor has cleared, whether or not a reviewer checked them.
        "awaiting_doctor": sum(1 for d in drugs for item in d["checks"] if not item["cleared"]),
        "drugs": drugs,
    }
